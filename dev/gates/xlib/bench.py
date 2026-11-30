#===============================================================================
# Copyright contributors to the oneDAL project
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#===============================================================================
"""`x bench`: per-cell paired runs of dense batch covariance through the public oneDAL C++ API.

The driver (dev/gates/bench/covariance/) is built against each release tree with CMake as the
oneAPI examples are, then every run is one process pinned with numactl. Cells come from the grid of
dev/gates/bench/covariance.toml; each is calibrated once on A, then the pairs run in rounds, cells
in random order and each pair's order random (seeded). A/A (A and B the same tree) checks the
predeclared precision; A/B applies the margin of a stage in budgets.toml.
"""

from __future__ import annotations

import json
import math
import os
import random
import zlib
from pathlib import Path

from . import stats
from .core import REPO, GateError
from .measure import capture, timed

CONFIG = "dev/gates/bench/covariance.toml"
DRIVER_SRC = "dev/gates/bench/covariance"


def cells(cfg: dict) -> list[dict]:
    """Every cell of the grid tables, named shape.dtype.isa.tN.options, in grid order."""
    out, seen = [], set()
    for g in cfg.get("grid", []):
        for shape in g["shapes"]:
            rows, cols = cfg["shapes"][shape]
            for t in g["threads"]:
                for dtype in g["dtypes"]:
                    for isa in g["isas"]:
                        for opt in g["options"]:
                            name = f"{shape}.{dtype}.{isa}.t{t}.{opt}"
                            if name in seen:
                                continue
                            seen.add(name)
                            out.append({"name": name, "rows": rows, "cols": cols, "threads": t, "dtype": dtype,
                                        "isa": isa, "options": opt,
                                        "seed": cfg["protocol"]["seed"] + zlib.crc32(name.encode())})
    return out


def pending(cfg: dict) -> tuple[set, str]:
    """The ISAs whose cells x bench does not measure, and why (`[pending]` of the config)."""
    p = cfg.get("pending", {})
    return set(p.get("isas", [])), p.get("reason", "")


def cell_pairs(protocol: dict, cell: dict) -> int:
    """Pairs of a cell: the protocol's, or more where `pairs_by_threads` (A/A only) names its thread count."""
    return max(int(protocol["pairs"]), protocol.get("pairs_by_threads", {}).get(str(cell["threads"]), 0))


def ab_protocol(protocol: dict, stage: dict) -> dict:
    """The protocol of an A/B run: every cell takes the stage's perf_repetitions pairs and its confidence."""
    out = {k: v for k, v in protocol.items() if k != "pairs_by_threads"}
    out.update(pairs=int(stage["perf_repetitions"]), confidence=stage["perf_confidence"])
    return out


def _count(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


# The protocol's numbers, each checked where the config names it (fixtures use a partial protocol).
PROTOCOL = (
    ("pairs", lambda x: _count(x) and x > 0, "a positive integer"),
    ("confidence", lambda x: stats.number(x) and 0 < x < 1, "a number between 0 and 1"),
    ("precision_pct", lambda x: stats.number(x) and 0 < x < 100, "a number above 0 and below 100"),
    ("warmup", lambda x: _count(x) and x >= 0, "an integer of at least 0"),
    ("warmup_s", lambda x: stats.number(x) and x >= 0, "a finite number of seconds, at least 0"),
    ("measure_s", lambda x: stats.number(x) and x > 0, "a finite number of seconds above 0"),
    ("min_iters", lambda x: _count(x) and x > 0, "a positive integer"),
    ("max_iters", lambda x: _count(x) and x > 0, "a positive integer"),
    ("seed", _count, "an integer"),
)


def config_problems(cfg: dict) -> list[str]:
    """A grid that names an unknown shape, ISA or thread count without pinning; a pending ISA the grid
    does not have, or without a reason; a protocol number out of its range (PROTOCOL); pairs_by_threads
    that is not a table, names a thread count the grid lacks, or gives one a value that is not a
    positive integer."""
    errors = []
    proto = cfg.get("protocol", {})
    for key, ok, what in PROTOCOL:
        if key in proto and not ok(proto[key]):
            errors.append(f"{CONFIG}: {key} must be {what}, not {proto[key]!r}")
    if not _count(proto.get("seed", 0)):
        return errors  # the cells' seeds derive from it, so there is no grid to check
    pins = cfg.get("runner", {}).get("pinning", {})
    grid = cells(cfg) if all(s in cfg.get("shapes", {}) for g in cfg.get("grid", []) for s in g["shapes"]) else []
    isas, reason = pending(cfg)
    errors += [f"{CONFIG}: pending ISA {i} is not an ISA of the grid" for i in sorted(isas - {c["isa"] for c in grid})]
    if isas and not (isinstance(reason, str) and reason.strip()):
        errors.append(f"{CONFIG}: [pending] names ISAs without a reason")
    if all(_count(proto.get(k)) for k in ("min_iters", "max_iters")) and proto["min_iters"] > proto["max_iters"]:
        errors.append(f"{CONFIG}: min_iters {proto['min_iters']} is above max_iters {proto['max_iters']}")
    by = proto.get("pairs_by_threads", {})
    if not isinstance(by, dict):
        errors.append(f"{CONFIG}: pairs_by_threads must be a table of thread count = pairs, not {by!r}")
        by = {}
    for t, n in by.items():
        if t not in {str(c["threads"]) for c in grid}:
            errors.append(f"{CONFIG}: pairs_by_threads names {t} threads, which no cell of the grid has")
        if not (isinstance(n, int) and not isinstance(n, bool) and n > 0):
            errors.append(f"{CONFIG}: pairs_by_threads.{t} must be a positive integer, not {n!r}")
    for c in grid:
        if str(c["threads"]) not in pins:
            errors.append(f"{CONFIG}: no pinning for {c['threads']} threads ({c['name']})")
        if c["isa"] not in cfg.get("isa", {}):
            errors.append(f"{CONFIG}: no MKL_ENABLE_INSTRUCTIONS value for {c['isa']} ({c['name']})")
    for g in cfg.get("grid", []):
        errors += [f"{CONFIG}: unknown shape {s}" for s in g["shapes"] if s not in cfg.get("shapes", {})]
    return sorted(set(errors))


def build_driver(release: Path, build: Path, logs: Path, tag: str) -> tuple[dict, list[dict]]:
    """Configure and build the driver against release (CXX=icpx, as .ci/scripts/test.sh --compiler icx);
    the arm is the driver and the library directory its runs must load."""
    env = {**os.environ, "CXX": "icpx"}
    cfg = release / "daal/latest/lib/cmake/oneDAL"
    steps = [timed(f"bench-cmake-{tag}", ["cmake", "-B", str(build), "-S", str(REPO / DRIVER_SRC),
                                          "-DCMAKE_BUILD_TYPE=Release", f"-DoneDAL_DIR={cfg}"],
                   REPO, logs / f"bench-build-{tag}.log", env)]
    if steps[-1].exit_code == 0:
        steps.append(timed(f"bench-build-{tag}", ["cmake", "--build", str(build)], REPO,
                           logs / f"bench-build-{tag}.log", env))
    driver = build / "covariance_bench"
    bad = [s for s in steps if s.exit_code != 0]
    if bad or not driver.is_file():
        raise GateError(f"building the benchmark driver failed; see {logs / f'bench-build-{tag}.log'}")
    libdir = (release / "daal/latest/lib/intel64").resolve()
    return {"tag": tag, "driver": driver, "libdir": libdir, "files": library_files(libdir)}, [s.as_dict() for s in steps]


def _run(arm: dict, cfg: dict, cell: dict, iters: int, warmup: int, extra_env: dict | None = None) -> dict:
    """One driver process for cell, with the arm's libraries first on LD_LIBRARY_PATH; its JSON line plus
    the median call time and the other output lines."""
    pin = cfg["runner"]["pinning"][str(cell["threads"])]
    cmd = ["numactl", *pin, str(arm["driver"]), "--rows", str(cell["rows"]), "--cols", str(cell["cols"]),
           "--dtype", cell["dtype"], "--isa", cell["isa"], "--options", cell["options"], "--seed",
           str(cell["seed"]), "--warmup", str(warmup), "--iters", str(iters)]
    path = os.environ.get("LD_LIBRARY_PATH", "")
    env = {**os.environ, "MKL_ENABLE_INSTRUCTIONS": cfg["isa"][cell["isa"]],
           "LD_LIBRARY_PATH": f"{arm['libdir']}:{path}" if path else str(arm["libdir"]), **(extra_env or {})}
    code, out = capture(cmd, env=env, timeout=3600)
    return parse_run(cell["name"], code, out)


RUN_KEYS = {"threads": int, "affinity": int, "checksum": str, "maxrss_kib": int, "loaded": list, "times_s": list}


def parse_run(name: str, code: int | None, out: str) -> dict:
    """The driver's JSON line with its median call time and the other output lines; GateError for a
    failed driver, no JSON line, malformed JSON or a missing or mistyped field."""
    line = next((s for s in out.splitlines() if s.startswith("{")), None)
    if code != 0 or line is None:
        raise GateError(f"{name}: driver exited {code}: {out.strip()[-400:]}")
    try:
        run = json.loads(line)
    except json.JSONDecodeError as e:
        raise GateError(f"{name}: driver printed malformed JSON ({e})") from e
    bad = [k for k, t in RUN_KEYS.items() if not isinstance(run.get(k) if isinstance(run, dict) else None, t)]
    if not bad and not all(isinstance(f, str) for f in run["loaded"]):
        bad = ["loaded as paths"]
    if bad or not run["times_s"] or not all(stats.number(t) and t > 0 for t in run["times_s"]):
        raise GateError(f"{name}: driver output lacks {', '.join(bad) or 'positive times_s'}")
    run["median_s"] = stats.median(run["times_s"])
    run["other"] = [s for s in out.splitlines() if not s.startswith("{")]
    return run


def library_files(libdir: Path) -> list[str]:
    """The files the oneDAL libraries of libdir resolve to (symlinks followed), as /proc/self/maps names them."""
    return sorted({r for p in libdir.glob("libonedal*.so*") if os.path.isfile(r := os.path.realpath(p))})


def arm_libraries(arm: dict, cfg: dict) -> list[str]:
    """The oneDAL library files one short run of the arm's driver maps, each a library file of the arm's
    release; every run of the arm must map exactly these (stats.run_problems)."""
    isa = next(c["isa"] for c in cells(cfg) if c["isa"] not in pending(cfg)[0])
    cell = {"name": f"libraries-{arm['tag']}", "rows": 1000, "cols": 16, "threads": 1, "dtype": "f64",
            "isa": isa, "options": "cov", "seed": 1}
    loaded = sorted(set(_run(arm, cfg, cell, 1, 0)["loaded"]))
    stray = [f for f in loaded if f not in arm["files"]]
    if not loaded or stray:
        raise GateError(f"arm {arm['tag']} mapped {', '.join(stray) or 'no oneDAL library'}, not a library of its release")
    return loaded


def arms_problem(a: Path, b: Path, sums_a: list[str], sums_b: list[str]) -> str | None:
    """An A/B run whose arms map oneDAL libraries of the same content (the set of sha256 of the files each
    arm's runs map, so a second copy of a file adds nothing): B would measure what A measures, whether
    --b names A's tree or another one aliasing it."""
    if set(sums_a) == set(sums_b):
        return (f"{b.as_posix()} and {a.as_posix()}: the runs of both map oneDAL libraries of the same content "
                "(sha256); an A/B run needs two different releases")
    return None


def _probe(arm: dict, cfg: dict, cell: dict, env: dict) -> dict | str:
    """One short run of cell for a probe; for a pending ISA a failed run is its message, not an error."""
    try:
        return _run(arm, cfg, cell, 1, 0, env)
    except GateError as e:
        if cell["isa"] not in pending(cfg)[0]:
            raise
        return f"probe failed: {e}"


def mkl_isa_lines(arm: dict, cfg: dict) -> dict:
    """The first MKL_VERBOSE line per ISA of the grid: the instruction set MKL reports it dispatched to."""
    out = {}
    for isa in sorted({c["isa"] for c in cells(cfg)}):
        cell = {"name": f"mkl-{isa}", "rows": 1000, "cols": 16, "threads": 1, "dtype": "f64", "isa": isa,
                "options": "cov", "seed": 1}
        run = _probe(arm, cfg, cell, {"MKL_VERBOSE": "1"})
        out[isa] = [run] if isinstance(run, str) else [s for s in run["other"] if "oneMKL" in s][:2] or ["no MKL_VERBOSE line"]
    return out


def dispatch_lines(arm: dict, cfg: dict) -> dict:
    """dtype.isa -> the DAAL kernel instantiations libisa_probe.so saw run when the arm's driver asked for
    that ISA; a request the dispatch does not honor shows another instantiation."""
    probe = arm["driver"].parent / "libisa_probe.so"
    out = {}
    for c in cells(cfg):
        key = f"{c['dtype']}.{c['isa']}"
        if key in out:
            continue
        cell = {**c, "name": f"probe-{key}", "rows": 1000, "cols": 16, "threads": 1, "options": "cov", "seed": 1}
        run = _probe(arm, cfg, cell, {"LD_PRELOAD": str(probe)})
        out[key] = [run] if isinstance(run, str) else (
            sorted({s.split(": ", 1)[1] for s in run["other"] if s.startswith("isa_probe: ")}) or ["no probe line"])
    return dict(sorted(out.items()))


def dispatch_problems(lines: dict, pend: set) -> tuple[list[str], list[str]]:
    """(problems, notes): a request of a gated ISA that the probe does not show honored fails the run; one
    of a pending ISA, a failed probe included, is only a note."""
    gated = {k: v for k, v in lines.items() if k.split(".")[1] not in pend}
    return dispatch_mismatches(gated), dispatch_mismatches({k: lines[k] for k in sorted(set(lines) - set(gated))})


def dispatch_mismatches(lines: dict) -> list[str]:
    """Requests whose probe lines do not name exactly the requested dtype and ISA: the cell does not
    measure the ISA it is named for."""
    names = {"f32": "float", "f64": "double"}
    out = []
    for key, seen in lines.items():
        dtype, isa = key.split(".")
        want = f"CovarianceDenseBatchKernel<{names[dtype]}, {isa}>::compute"
        if seen != [want]:
            out.append(f"{key}: requested {want}, ran {', '.join(seen)}")
    return out


def _brief(run: dict) -> dict:
    """A run for the log: its output lines other than the JSON line are cut to the last 5."""
    return {**run, "other": run["other"][-5:]}


def run_pairs(arm_a: dict, arm_b: dict, cfg: dict, todo: list[dict], log: Path, protocol: dict, rec: dict) -> None:
    """Calibrate every cell on A (timed and untimed calls per run from measure_s and warmup_s), then run
    rounds, each cell in as many as cell_pairs gives it, filling rec (cell name -> its record) as it
    goes, so a failure leaves what ran."""
    p = cfg["protocol"]
    pairs = {c["name"]: cell_pairs(protocol, c) for c in todo}
    rng = random.Random(p["seed"])
    arms = {"A": arm_a, "B": arm_b}
    with open(log, "a", encoding="utf-8") as f:
        for c in todo:
            cal = _run(arm_a, cfg, c, 3, p["warmup"])
            iters = stats.calibrate_iters(cal["median_s"], p["measure_s"], p["min_iters"], p["max_iters"])
            warm = stats.calibrate_iters(cal["median_s"], p.get("warmup_s", 0), p["warmup"], p["max_iters"])
            rec[c["name"]] = {**c, "iters": iters, "warmup": warm, "calibration_s": cal["median_s"], "pairs": [],
                              "problems": stats.run_problems(c["name"], cal, c["threads"], arm_a["files"])}
            f.write(json.dumps({"calibrate": c["name"], "iters": iters, "warmup": warm, "run": _brief(cal)}) + "\n")
            f.flush()
        for r in range(max(pairs.values())):
            order = [c for c in todo if r < pairs[c["name"]]]
            rng.shuffle(order)
            for c in order:
                first = rng.choice("AB")
                runs = {}
                for side in (first, "B" if first == "A" else "A"):
                    runs[side] = _run(arms[side], cfg, c, rec[c["name"]]["iters"], rec[c["name"]]["warmup"])
                    rec[c["name"]]["problems"] += stats.run_problems(c["name"], runs[side], c["threads"],
                                                                     arms[side]["files"])
                pair = {"round": r + 1, "first": first, **{f"{s}_s": runs[s]["median_s"] for s in "AB"},
                        **{f"{s}_checksum": runs[s]["checksum"] for s in "AB"},
                        **{f"{s}_maxrss_kib": runs[s]["maxrss_kib"] for s in "AB"}}
                rec[c["name"]]["pairs"].append(pair)
                f.write(json.dumps({"cell": c["name"], **pair, "A": _brief(runs["A"]), "B": _brief(runs["B"])}) + "\n")
                f.flush()


def summarize(rec: dict, protocol: dict, aa: bool, margin_pct) -> tuple[list[dict], list[str]]:
    """Per-cell summary and the problems the gate fails on: run problems, then the A/A precision or
    the A/B verdict of each cell."""
    out, problems = [], []
    for name, r in rec.items():
        d = [math.log(p["B_s"] / p["A_s"]) for p in r["pairs"]]
        ci = stats.median_interval(d, protocol["confidence"]) if d else None
        cell_problems = sorted(set(r["problems"]))
        cell_problems += (stats.aa_problems(name, d, protocol["confidence"], protocol["precision_pct"]) if aa
                          else stats.ab_problems(name, d, protocol["confidence"], margin_pct))
        problems += cell_problems
        sums = {s: sorted({p[f"{s}_checksum"] for p in r["pairs"]}) for s in "AB"}
        out.append({
            "cell": name, "iters": r["iters"], "warmup": r.get("warmup"), "calibration_s": r["calibration_s"],
            "pairs": len(d),
            "median_A_s": stats.median([p["A_s"] for p in r["pairs"]]) if d else None,
            "median_B_s": stats.median([p["B_s"] for p in r["pairs"]]) if d else None,
            "median_pct": round(stats.pct(stats.median(d)), 3) if d else None,
            "interval_pct": [round(stats.pct(ci[0]), 3), round(stats.pct(ci[1]), 3)] if ci else None,
            "coverage": round(ci[2], 4) if ci else None,
            "d": [round(x, 6) for x in d], "first": "".join(p["first"] for p in r["pairs"]),
            "checksums_A": sums["A"], "checksums_B": sums["B"],
            "maxrss_kib": sorted({p[f"{s}_maxrss_kib"] for p in r["pairs"] for s in "AB"}),
            "ok": not cell_problems,
        })
    return out, problems


def host_model() -> str:
    try:
        text = Path("/proc/cpuinfo").read_text()
    except OSError:
        return ""
    return next((line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("model name")), "")
