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
import re
import tomllib
import zlib
from pathlib import Path

from . import stats
from .core import REPO, GateError, sha256_text
from .measure import capture, timed

CONFIG = "dev/gates/bench/covariance.toml"
DRIVER_SRC = "dev/gates/bench/covariance"


def cells(cfg: dict) -> list[dict]:
    """Every cell of the grid tables of a valid config, named shape.dtype.isa.tN.options, in grid order."""
    out, seen = [], set()
    for g in cfg["grid"]:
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
                            out.append({"name": name, "shape": shape, "rows": rows, "cols": cols, "threads": t, "dtype": dtype,
                                        "isa": isa, "options": opt,
                                        "seed": cfg["protocol"]["seed"] + zlib.crc32(name.encode())})
    return out


def pending(cfg: dict) -> tuple[set, str]:
    """The ISAs whose cells x bench does not measure, and why (`[pending]` of the config)."""
    return set(cfg["pending"]["isas"]), cfg["pending"]["reason"]


def gated(cfg: dict, cell: dict) -> bool:
    """A measured cell's statistic is part of the gate unless the cell is in a class of `[reported]`: its
    thread count is one of the class's and, if the class names shapes, so is its shape."""
    return not any(cell["threads"] in c["threads"] and cell["shape"] in c.get("shapes", [cell["shape"]])
                   for c in cfg["reported"]["class"])


def exempt(cfg: dict, todo: list[dict], aa: bool, aa_entry, config_sha: str) -> list[str]:
    """The cells of todo whose verdict is reported, not gated: those of a [reported] class; in an A/B
    run only once an A/A run passed with this config (aa_entry, gate `bench`, with its config_sha256),
    else none, so a class added after the confirming A/A run exempts nothing."""
    names = [c["name"] for c in todo if not gated(cfg, c)]
    data = aa_entry.get("data") if isinstance(aa_entry, dict) else None
    confirmed = isinstance(data, dict) and aa_entry.get("exit_code") == 0 and data.get("config_sha256") == config_sha
    return names if aa or confirmed else []


def probe_threads(cfg: dict) -> int:
    """The thread count of the probe runs (libraries, MKL ISA, kernel dispatch): the grid's smallest."""
    return min(t for g in cfg["grid"] for t in g["threads"])


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _strs(x, allowed=None) -> bool:
    return isinstance(x, list) and all(isinstance(v, str) and v and (allowed is None or v in allowed) for v in x)


# The schema of the config: each table's keys, every one required, no other; (test, what it must be).
PROTOCOL = {
    "pairs": (lambda x: _int(x) and x > 0, "a positive integer"),
    "confidence": (lambda x: stats.number(x) and 0 < x < 1, "a number between 0 and 1"),
    "precision_pct": (lambda x: stats.number(x) and 0 < x < 100, "a number above 0 and below 100"),
    "warmup": (lambda x: _int(x) and x >= 0, "an integer of at least 0"),
    "warmup_s": (lambda x: stats.number(x) and x >= 0, "a finite number of seconds, at least 0"),
    "measure_s": (lambda x: stats.number(x) and x > 0, "a finite number of seconds above 0"),
    "min_iters": (lambda x: _int(x) and x > 0, "a positive integer"),
    "max_iters": (lambda x: _int(x) and x > 0, "a positive integer"),
    "seed": (lambda x: _int(x) and 0 <= x < 2 ** 63, "an integer from 0 to 2^63 - 1"),
}
DTYPES = ("f32", "f64")
OPTIONS = ("cov", "cov_ac", "cor")  # the driver's --options
TABLES = ("protocol", "shapes", "isa", "pending", "reported", "runner", "grid")
NAME = re.compile(r"[a-z][a-z0-9_]*")
GRID_KEYS = ("shapes", "threads", "dtypes", "isas", "options")


def _keys(where: str, table, keys) -> list[str]:
    if not isinstance(table, dict):
        return [f"{CONFIG}: {where} must be a table"]
    return ([f"{CONFIG}: {where} lacks {k}" for k in keys if k not in table]
            + [f"{CONFIG}: {where} has an unknown key {k}" for k in table if k not in keys])


def config_problems(cfg: dict) -> list[str]:
    """Every way cfg departs from the schema: a missing or unknown table or key, a protocol number out of
    its range (PROTOCOL), a shape that is not two positive integers, a grid naming an unknown shape, ISA,
    dtype or option or a thread count without pinning, pinning for no thread count of the grid, a pending
    ISA or a reported class the grid cannot hold or without a reason, min_iters above max_iters, no
    measured cell, no gated one, or a reported class of fewer than two measured cells. Nothing else of
    the config is read before it has none."""
    errors = _keys("the config", cfg, TABLES)
    if errors:
        return errors
    proto = cfg["protocol"]
    errors += _keys("[protocol]", proto, PROTOCOL)
    errors += [f"{CONFIG}: protocol.{k} must be {what}, not {proto[k]!r}"
               for k, (ok, what) in PROTOCOL.items() if isinstance(proto, dict) and k in proto and not ok(proto[k])]
    if not errors and proto["min_iters"] > proto["max_iters"]:
        errors.append(f"{CONFIG}: min_iters {proto['min_iters']} is above max_iters {proto['max_iters']}")
    shapes, isa = cfg["shapes"], cfg["isa"]
    if not (isinstance(shapes, dict) and shapes):
        errors.append(f"{CONFIG}: [shapes] must name at least one shape")
        shapes = {}
    errors += [f"{CONFIG}: shapes.{k} must be [rows, columns], two positive integers, not {v!r}"
               for k, v in shapes.items() if not (isinstance(v, list) and len(v) == 2 and all(_int(n) and n > 0 for n in v))]
    errors += [f"{CONFIG}: {kind} name {k!r} must start with a lower-case letter and hold only lower-case letters, "
               "digits and _ (it is part of cell names)"
               for kind, table in (("shape", shapes), ("ISA", isa if isinstance(isa, dict) else {}))
               for k in table if not NAME.fullmatch(k)]
    if not (isinstance(isa, dict) and isa and all(isinstance(v, str) and v for v in isa.values())):
        errors.append(f"{CONFIG}: [isa] must map each ISA to its MKL_ENABLE_INSTRUCTIONS value")
        isa = {}
    runner = cfg["runner"]
    errors += _keys("[runner]", runner, ("cpu_model", "pinning"))
    pins = runner.get("pinning") if isinstance(runner, dict) else None
    if isinstance(runner, dict) and not (isinstance(runner.get("cpu_model"), str) and runner["cpu_model"]):
        errors.append(f"{CONFIG}: runner.cpu_model must be the CPU model name")
    if not (isinstance(pins, dict) and all(k.isdigit() and _strs(v) and v for k, v in pins.items())):
        errors.append(f"{CONFIG}: [runner.pinning] must map each thread count to its numactl arguments")
        pins = {}
    grid = cfg["grid"]
    if not (isinstance(grid, list) and grid):
        errors.append(f"{CONFIG}: [[grid]] must hold at least one table")
        grid = []
    threads = set()
    for i, g in enumerate(grid):
        bad = _keys(f"grid {i + 1}", g, GRID_KEYS)
        if not bad:
            for k, allowed in (("shapes", shapes), ("dtypes", DTYPES), ("isas", isa), ("options", OPTIONS)):
                if not (_strs(g[k], allowed) and g[k]):
                    bad.append(f"{CONFIG}: grid {i + 1} {k} must be a non-empty list of {', '.join(allowed) or k}, "
                               f"not {g[k]!r}")
            if not (isinstance(g["threads"], list) and g["threads"] and all(_int(t) and t > 0 for t in g["threads"])):
                bad.append(f"{CONFIG}: grid {i + 1} threads must be a non-empty list of positive integers")
            else:
                threads |= set(g["threads"])
        errors += bad
    errors += [f"{CONFIG}: no pinning for {t} threads" for t in sorted(threads) if str(t) not in pins]
    errors += [f"{CONFIG}: pinning for {k} threads, which no grid table has" for k in sorted(pins)
               if k.isdigit() and int(k) not in threads]
    errors += _pending_problems(cfg["pending"], {i for g in grid if isinstance(g, dict) and _strs(g.get("isas"))
                                                 for i in g["isas"]})
    errors += _reported_problems(cfg["reported"], shapes, threads)
    if errors:
        return errors
    measured = [c for c in cells(cfg) if c["isa"] not in cfg["pending"]["isas"]]
    if not measured:
        errors.append(f"{CONFIG}: every cell of the grid is pending; nothing is measured")
    elif not any(gated(cfg, c) for c in measured):
        errors.append(f"{CONFIG}: every measured cell is in a class of [reported]; nothing is gated")
    for i, c in enumerate(cfg["reported"]["class"]):
        n = sum(not gated({"reported": {"class": [c]}}, m) for m in measured)
        if n < 2:
            errors.append(f"{CONFIG}: reported class {i + 1} holds {n} measured cell(s); a class is a regime "
                          "of the runner, at least two cells, never a single cell's exemption")
    return errors


def _pending_problems(t, isas: set) -> list[str]:
    bad = _keys("[pending]", t, ("isas", "reason"))
    if not bad:
        if not (_strs(t["isas"]) and all(v in isas for v in t["isas"])):
            bad.append(f"{CONFIG}: pending.isas must list isas of the grid, not {t['isas']!r}")
        if not isinstance(t["reason"], str) or (t["isas"] and not t["reason"].strip()):
            bad.append(f"{CONFIG}: [pending] names isas without a reason")
    return bad


def _reported_problems(t, shapes: dict, threads: set) -> list[str]:
    """[reported]: a reason and a list of classes, each a table of thread counts of the grid (integers),
    optionally narrowed to shapes of the grid; a class is a regime of the runner, never one cell, so it
    names neither dtypes nor options."""
    bad = _keys("[reported]", t, ("class", "reason"))
    if bad:
        return bad
    classes = t["class"]
    if not (isinstance(classes, list) and all(isinstance(c, dict) for c in classes)):
        return [f"{CONFIG}: reported.class must be a list of tables, not {classes!r}"]
    for i, c in enumerate(classes):
        where = f"reported class {i + 1}"
        bad += [f"{CONFIG}: {where} has an unknown key {k}" for k in c if k not in ("threads", "shapes")]
        if not (isinstance(c.get("threads"), list) and c["threads"] and all(_int(v) and v in threads for v in c["threads"])):
            bad.append(f"{CONFIG}: {where} threads must be a non-empty list of thread counts of the grid, "
                       f"not {c.get('threads')!r}")
        if "shapes" in c and not (_strs(c["shapes"], shapes) and c["shapes"]):
            bad.append(f"{CONFIG}: {where} shapes must be a non-empty list of shapes of the grid, not {c['shapes']!r}")
    if not isinstance(t["reason"], str) or (classes and not t["reason"].strip()):
        bad.append(f"{CONFIG}: [reported] names classes without a reason")
    return bad


def read_config(text_of) -> tuple[dict, str]:
    """(config, sha256 of its text) from one call of text_of(): what x bench parses, records and checks the
    A/A confirmation against is one snapshot of the file."""
    text = text_of()
    return load_config(text), sha256_text(text)


def load_config(text: str) -> dict:
    """The config of x bench, parsed and checked against the schema once; GateError with every problem."""
    try:
        cfg = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise GateError(f"{CONFIG}: {e}") from e
    errors = config_problems(cfg)
    if errors:
        raise GateError("; ".join(errors))
    return cfg


def ab_protocol(protocol: dict, stage: dict, name: str) -> dict:
    """The protocol of an A/B run: every cell takes the stage's perf_repetitions pairs and its confidence;
    GateError unless the stage gives a positive integer, a confidence in (0, 1) and a finite margin >= 0."""
    checks = (("perf_repetitions", PROTOCOL["pairs"]), ("perf_confidence", PROTOCOL["confidence"]),
              ("perf_margin_pct", (lambda x: stats.number(x) and x >= 0, "a finite number of at least 0")))
    bad = [f"{k} must be {what}, not {stage.get(k)!r}" for k, (ok, what) in checks if not ok(stage.get(k))]
    if bad:
        raise GateError(f"[stages.{name}] for an A/B run: " + "; ".join(bad))
    return {**protocol, "pairs": stage["perf_repetitions"], "confidence": stage["perf_confidence"]}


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
    cell = {"name": f"libraries-{arm['tag']}", "rows": 1000, "cols": 16, "threads": probe_threads(cfg), "dtype": "f64",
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
        cell = {"name": f"mkl-{isa}", "rows": 1000, "cols": 16, "threads": probe_threads(cfg), "dtype": "f64", "isa": isa,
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
        cell = {**c, "name": f"probe-{key}", "rows": 1000, "cols": 16, "threads": probe_threads(cfg), "options": "cov",
                "seed": 1}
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
    protocol["pairs"] rounds, cells in random order, filling rec (cell name -> its record) as it goes."""
    p = protocol
    rng = random.Random(p["seed"])
    arms = {"A": arm_a, "B": arm_b}
    with open(log, "a", encoding="utf-8") as f:
        for c in todo:
            cal = _run(arm_a, cfg, c, 3, p["warmup"])
            iters = stats.calibrate_iters(cal["median_s"], p["measure_s"], p["min_iters"], p["max_iters"])
            warm = stats.calibrate_iters(cal["median_s"], p["warmup_s"], p["warmup"], p["max_iters"])
            rec[c["name"]] = {**c, "iters": iters, "warmup": warm, "calibration_s": cal["median_s"], "pairs": [],
                              "problems": stats.run_problems(c["name"], cal, c["threads"], arm_a["files"])}
            f.write(json.dumps({"calibrate": c["name"], "iters": iters, "warmup": warm, "run": _brief(cal)}) + "\n")
            f.flush()
        for r in range(p["pairs"]):
            order = list(todo)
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


def summarize(rec: dict, protocol: dict, aa: bool, margin_pct, reported: set = frozenset()) -> tuple[list[dict], list[str]]:
    """Per-cell summary and the problems the gate fails on: the run problems of every cell, then the A/A
    precision or the A/B verdict of each cell not in reported; a reported cell's verdict stays in its
    summary (`ok`, `problems`)."""
    out, problems = [], []
    for name, r in rec.items():
        d = [math.log(p["B_s"] / p["A_s"]) for p in r["pairs"]]
        ci = stats.median_interval(d, protocol["confidence"]) if d else None
        run_p = sorted(set(r["problems"]))
        stat_p = (stats.aa_problems(name, d, protocol["confidence"], protocol["precision_pct"]) if aa
                  else stats.ab_problems(name, d, protocol["confidence"], margin_pct))
        problems += run_p + ([] if name in reported else stat_p)
        sums = {s: sorted({p[f"{s}_checksum"] for p in r["pairs"]}) for s in "AB"}
        out.append({
            "cell": name, "gated": name not in reported, "iters": r["iters"], "warmup": r["warmup"],
            "calibration_s": r["calibration_s"], "pairs": len(d),
            "median_A_s": stats.median([p["A_s"] for p in r["pairs"]]) if d else None,
            "median_B_s": stats.median([p["B_s"] for p in r["pairs"]]) if d else None,
            "median_pct": round(stats.pct(stats.median(d)), 3) if d else None,
            "interval_pct": [round(stats.pct(ci[0]), 3), round(stats.pct(ci[1]), 3)] if ci else None,
            "coverage": round(ci[2], 4) if ci else None,
            "d": d, "A_s": [p["A_s"] for p in r["pairs"]], "B_s": [p["B_s"] for p in r["pairs"]],
            "first": "".join(p["first"] for p in r["pairs"]),
            "checksums_A": sums["A"], "checksums_B": sums["B"],
            "maxrss_kib": sorted({p[f"{s}_maxrss_kib"] for p in r["pairs"] for s in "AB"}),
            "ok": not run_p and not stat_p, "problems": run_p + stat_p,
        })
    return out, problems


def host_model() -> str:
    try:
        text = Path("/proc/cpuinfo").read_text()
    except OSError:
        return ""
    return next((line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("model name")), "")
