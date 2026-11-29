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
"""`x build`, `x test`, `x bench` of tracer T0 (dev/rust-migration/tracers/T0.md).

They run in the environment they are given (T0.md: `source /opt/intel/oneapi/setvars.sh`), refuse
a host that fails the T0 preflight before running anything, write their entry of
dev/gates/results/T0.json and their logs under __work_t0/logs/. The decision rules (refusal, test
counts, the comparison with the baseline, the benchmark statistics) are functions the fixtures of
`t0_verbs`, `identity` and `bench_stats` run on recorded inputs.
"""

from __future__ import annotations

import fnmatch
import json
import math
import os
import re
import shlex
import shutil
import statistics
import time
from pathlib import Path

from . import artifacts, bench, preflight, results
from .core import REPO, Ctx, GateError
from .measure import capture, host_conditions, timed

MAKE = ["make", "-f", "makefile", "daal", "oneapi_c", "PLAT=lnx32e"]
BAZEL_RELEASE = ["bazel", "build", "//:release", "--release_dpc=false"]
BAZEL_TEST = ["bazel", "test", "--config=host", "--cpu=avx2", "--test_output=errors"]
BAZEL_TARGETS = {"covariance": "//cpp/oneapi/dal/algo/covariance:tests", "pca": "//cpp/oneapi/dal/algo/pca:tests"}
BAZEL_COMPILED = "bazel-bin/cpp/oneapi/dal/algo/covariance/test_batch_host"
SMOKE = [".ci/scripts/test.sh", "--test-kind", "examples", "--build-dir", "__release_lnx", "--compiler", "icx",
         "--build-system", "cmake"]
INTERFACES = ("daal/cpp", "oneapi/cpp")
LINK_MODES = ("static", "dynamic")


def refusal(host: dict) -> list[str]:
    """The T0 preflight rows a host misses; any of them makes x build, x test and x bench refuse."""
    return [f"missing: {r.item} ({r.found})" for r in preflight.evaluate(host) if r.need == "T0" and not r.ok]


def _host() -> dict:
    host = preflight.probe()
    missing = refusal(host)
    if missing:
        raise GateError("this host fails the T0 preflight (python dev/gates/tools/t0_preflight.py), so nothing "
                        "ran and no results were written:\n  " + "\n  ".join(missing))
    return host


def _toolchain(host: dict) -> dict:
    rows = preflight.evaluate(host)
    return preflight.results_entry(host, rows, preflight.exit_code(rows))["toolchain"]


def _logs(args, verb: str) -> Path:
    base = Path(args.logs) if args.logs else REPO / "__work_t0" / "logs"
    d = base / f"{verb}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _record(args, gate: str, code: int, host: dict, data: dict) -> None:
    path = results.record("T0", gate, code, _toolchain(host), data, Path(args.results) if args.results else None)
    print(f"results: {path} (gate {gate}, exit {code})")


def _stage(budgets: dict, stage: str) -> dict:
    table = budgets.get("stages", {}).get(stage, {})
    return {**table, "status": table.get("status", "frozen" if table.get("frozen") else "unset")}


def step_problems(steps: list) -> list[str]:
    return [f"{s.name}: exit {s.exit_code} ({shlex.join(s.cmd)}; log {s.log})" for s in steps if s.exit_code != 0]


def bep_summary(text: str) -> dict[str, str]:
    """Test label -> overall status from a Bazel --build_event_json_file (one JSON event per line)."""
    out = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        label = ev.get("id", {}).get("testSummary", {}).get("label")
        if label:
            out[label] = ev.get("testSummary", {}).get("overallStatus", "NO_STATUS")
    return out


def bep_problems(name: str, exit_code: int | None, summary: dict[str, str]) -> list[str]:
    """A Bazel test step fails on a nonzero exit, no test summary, or a test not PASSED."""
    out = [f"bazel test {name}: exit {exit_code}"] if exit_code != 0 else []
    if not summary:
        out.append(f"bazel test {name}: no test ran")
    out += [f"bazel test {name}: {label} {status}" for label, status in sorted(summary.items()) if status != "PASSED"]
    return out


_MODE = re.compile(r"^Link mode:\s*(\S+)")
_RESULT = re.compile(r"^\d\d:\d\d:\d\d (PASSED|FAILED|BUILD FAILED|CMAKE GENERATE FAILED)\s*(\S*)")


def smoke_summary(text: str) -> dict[str, dict]:
    """Per link mode of .ci/scripts/test.sh output: examples PASSED and FAILED, and build failures."""
    out: dict[str, dict] = {}
    mode = None
    for line in text.splitlines():
        if m := _MODE.match(line.strip()):
            mode = m.group(1)
            out.setdefault(mode, {"passed": [], "failed": [], "build_failed": 0})
        elif (m := _RESULT.match(line.strip())) and mode:
            kind, example = m.groups()
            if kind == "PASSED":
                out[mode]["passed"].append(example)
            elif kind == "FAILED":
                out[mode]["failed"].append(example)
            else:
                out[mode]["build_failed"] += 1
    return out


def smoke_problems(name: str, exit_code: int | None, summary: dict[str, dict]) -> list[str]:
    """A package smoke test fails on a nonzero exit, a missing link mode, a mode without a passed
    example, a failed example or a failed CMake step."""
    out = [f"smoke {name}: exit {exit_code}"] if exit_code != 0 else []
    for mode in LINK_MODES:
        s = summary.get(mode)
        if s is None:
            out.append(f"smoke {name}: no {mode} link mode ran")
            continue
        if not s["passed"]:
            out.append(f"smoke {name} {mode}: no example passed")
        out += [f"smoke {name} {mode}: {e} FAILED" for e in s["failed"]]
        if s["build_failed"]:
            out.append(f"smoke {name} {mode}: {s['build_failed']} CMake step(s) failed")
    return out


def abi_problem(name: str, status: int | None, output: str) -> str | None:
    """Any nonzero abidiff status fails, 4 (a change abidiff calls compatible) included; abi_check.sh
    ignores 4, this gate does not."""
    if status == 0:
        return None
    first = next((s for s in output.splitlines() if s.strip()), "")
    return f"abidiff {name}: status {status}: {first[:200]}"


def _abidw(lib: Path, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    code, text = capture(["abidw", "--no-corpus-path", "--out-file", str(out), str(lib)])
    if code != 0:
        raise GateError(f"abidw {lib}: exit {code}: {text.strip()[:300]}")


def _stat(xs: list[float]) -> dict:
    return {"n": len(xs), "mean": round(statistics.mean(xs), 2), "min": min(xs), "max": max(xs),
            "stdev": round(statistics.stdev(xs), 2) if len(xs) > 1 else None} if xs else {}


STAMP = "__work_t0/release.json"


def _tree_state() -> dict:
    """HEAD and whether tracked files differ from it, as the results JSON records them."""
    return {"sha": capture(["git", "rev-parse", "HEAD"], cwd=REPO, stdout_only=True)[1].strip(),
            "dirty": bool(capture(["git", "status", "--porcelain", "--untracked-files=no", "--", ".",
                                   f":(exclude){results.RESULTS}"], cwd=REPO, stdout_only=True)[1].strip())}


def _lib_digests(libdir: Path) -> dict:
    return {p.name: artifacts.sha256_file(p) for p in sorted(libdir.glob("lib*")) if not p.is_symlink()}


def release_problems(stamp: dict | None, state: dict, digests: dict) -> list[str]:
    """Why the Make release in the tree is not the one x build made from this tree: no stamp, another
    commit or dirty state, or libraries that changed since."""
    if not stamp:
        return [f"no {STAMP}: the release was not built by x build; run x build"]
    out = []
    if (stamp.get("sha"), stamp.get("dirty")) != (state["sha"], state["dirty"]):
        out.append(f"the release was built at {stamp.get('sha')} (dirty {stamp.get('dirty')}), the tree is at "
                   f"{state['sha']} (dirty {state['dirty']}); run x build")
    changed = sorted(k for k in set(stamp.get("libraries", {})) | set(digests)
                     if stamp.get("libraries", {}).get(k) != digests.get(k))
    if changed:
        out.append(f"libraries changed since x build: {', '.join(changed)}")
    return out


def _release(verb: str) -> dict:
    stamp_path = REPO / STAMP
    stamp = json.loads(stamp_path.read_text(encoding="utf-8")) if stamp_path.is_file() else None
    problems = release_problems(stamp, _tree_state(), _lib_digests(REPO / artifacts.MAKE_LIBDIR))
    if problems:
        raise GateError(f"x {verb} tests the release x build made from this tree: " + "; ".join(problems))
    return stamp


def build(args) -> int:
    host = _host()
    logs = _logs(args, "build")
    budgets = Ctx(root=REPO).budgets()
    s1 = _stage(budgets, "S1")
    if not args.record_baseline and not (REPO / artifacts.BASELINE).is_file():
        raise GateError(f"no {artifacts.BASELINE}; record it with x build --record-baseline")
    jobs = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1  # $(nproc)
    steps, reps, abi = [], [], {"self": {}, "reproducible": {}, "baseline": {}}
    problems: list[str] = []
    before = host_conditions()
    for i in range(1, args.repeat + 1):
        for d in ("__work", "__release_lnx"):
            shutil.rmtree(REPO / d, ignore_errors=True)
        steps.append(timed(f"make-{i}", MAKE + [f"-j{jobs}"], REPO, logs / f"make-{i}.log"))
        if steps[-1].exit_code != 0:
            break
        mk = artifacts.describe(REPO / artifacts.MAKE_LIBDIR)
        (REPO / STAMP).parent.mkdir(parents=True, exist_ok=True)
        stamp = {**_tree_state(), "libraries": _lib_digests(REPO / artifacts.MAKE_LIBDIR)}
        (REPO / STAMP).write_text(json.dumps(stamp, indent=1) + "\n", encoding="utf-8")
        for lib in mk[0]["shared"]:
            path = REPO / artifacts.MAKE_LIBDIR / lib
            _abidw(path, logs / f"abi-{i}" / f"{lib}.abi")
            code, out = capture(["abidiff", "--no-show-locs", str(logs / f"abi-{i}" / f"{lib}.abi"), str(path)])
            abi["self"][f"{i}/{lib}"] = code
            problems += [p for p in [abi_problem(f"self-check {i}/{lib}", code, out)] if p]
            if i > 1:
                code, out = capture(["abidiff", "--no-show-locs", str(logs / "abi-1" / f"{lib}.abi"),
                                     str(logs / f"abi-{i}" / f"{lib}.abi")])
                abi["reproducible"][f"1-{i}/{lib}"] = code
                problems += [p for p in [abi_problem(f"build 1 vs {i} {lib}", code, out)] if p]
        # A clean Bazel build: no outputs and a new server; the downloaded repositories stay.
        steps.append(timed(f"bazel-clean-{i}", ["bazel", "clean"], REPO, logs / f"bazel-{i}.log"))
        steps.append(timed(f"bazel-shutdown-{i}", ["bazel", "shutdown"], REPO, logs / f"bazel-{i}.log"))
        code, out = capture(["bazel", "info", "server_pid"], cwd=REPO, stdout_only=True)
        pid = int(out.strip()) if code == 0 and out.strip().isdigit() else None
        steps.append(timed(f"bazel-{i}", BAZEL_RELEASE, REPO, logs / f"bazel-{i}.log", roots=(pid,) if pid else ()))
        if steps[-1].exit_code != 0:
            break
        reps.append({"make": mk, "bazel": artifacts.describe(REPO / artifacts.BAZEL_LIBDIR)})
    problems = step_problems(steps) + problems
    after = host_conditions()
    walls = {t: [s.wall_s for s in steps if re.fullmatch(f"{t}-\\d+", s.name) and s.exit_code == 0]
             for t in ("make", "bazel")}
    data: dict = {"jobs": jobs, "repeat": args.repeat, "commands": [s.as_dict() for s in steps],
                  "wall_s": {t: _stat(w) for t, w in walls.items()}, "host_before": before, "host_after": after,
                  "abidiff_status": abi, "budgets_S1": s1}
    if len(reps) == args.repeat:
        last = reps[-1]
        repro = {"problems": [], "notes": []}
        for k, rep in enumerate(reps[1:], 2):
            for t in ("make", "bazel"):
                p, n = artifacts.compare(f"{t} 1 vs {k}", reps[0][t][0], rep[t][0], reps[0][t][1], rep[t][1], math.inf)
                repro["problems"] += p
                repro["notes"] += n
        problems += repro["problems"]
        data["reproducible"] = repro
        data["make_vs_bazel"] = artifacts.compare("make vs bazel", last["make"][0], last["bazel"][0],
                                                  last["make"][1], last["bazel"][1], math.inf)
        data["libraries"] = {t: {lib: {k: v[k] for k in ("export_count", "soname", "needed", "normalized_bytes",
                                                         "file_bytes", "comment") if k in v}
                                     for kind in ("shared", "static") for lib, v in last[t][0][kind].items()}
                             for t in ("make", "bazel")}
        if args.record_baseline:
            _write_baseline(last, walls, host, before, logs / f"abi-{args.repeat}")
            data["baseline"] = {"mode": "recorded", "path": artifacts.BASELINE}
        else:
            data["baseline"] = _compare_baseline(last, walls, s1)
            problems += data["baseline"]["problems"]
            print(f"x build: compared with {artifacts.BASELINE} under [stages.S1], status {s1['status']}"
                  + ("" if s1["status"] == "frozen" else " (not frozen: the owner has not approved these budgets)"))
    data["problems"] = problems
    for p in problems:
        print(f"FAIL {p}")
    code = 1 if problems else 0
    _record(args, "baseline" if args.record_baseline else "build", code, host, data)
    return code


def _write_baseline(last: dict, walls: dict, host: dict, conditions: dict, abi_dir: Path) -> None:
    base_dir = REPO / artifacts.BASELINE_DIR
    shutil.rmtree(base_dir, ignore_errors=True)
    for t in ("make", "bazel"):
        artifacts.write_exports(REPO, t, last[t][1])
    (base_dir / "abi").mkdir(parents=True, exist_ok=True)
    for f in sorted(abi_dir.glob("*.abi")):
        (base_dir / "abi" / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    head = capture(["git", "rev-parse", "HEAD"], cwd=REPO)[1].strip()
    manifest = {"sha": head, "recorded_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "commands": {"make": " ".join(MAKE) + " -j<nproc>", "bazel": " ".join(BAZEL_RELEASE)},
                "libdirs": {"make": artifacts.MAKE_LIBDIR, "bazel": artifacts.BAZEL_LIBDIR},
                "host": {k: host.get(k) for k in ("os", "arch", "cpu_model", "cores", "ram_bytes")},
                "conditions": conditions, "toolchain": _toolchain(host),
                "build_wall_s": walls, "trees": {t: last[t][0] for t in ("make", "bazel")}}
    (REPO / artifacts.BASELINE).write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8",
                                           newline="\n")


def _compare_baseline(last: dict, walls: dict, s1: dict) -> dict:
    manifest, exports = artifacts.read_baseline(REPO)
    problems, notes = [], []
    for t in ("make", "bazel"):
        p, n = artifacts.compare(t, manifest["trees"][t], last[t][0], exports[t], last[t][1], s1.get("size_growth_pct"))
        problems += p
        notes += n
        bt = artifacts.build_time_problem(t, manifest["build_wall_s"][t], walls[t], s1.get("build_time_growth_pct"))
        problems += [bt] if bt else []
    status = {}
    for lib in sorted(manifest["trees"]["make"]["shared"]):
        ref, cur = REPO / artifacts.BASELINE_DIR / "abi" / f"{lib}.abi", REPO / artifacts.MAKE_LIBDIR / lib
        code, out = capture(["abidiff", "--no-show-locs", str(ref), str(cur)]) if cur.is_file() else (None, "missing")
        status[lib] = code
        problems += [p for p in [abi_problem(f"baseline {lib}", code, out)] if p]
    return {"mode": "compared", "sha": manifest.get("sha"), "problems": problems, "notes": notes,
            "abidiff_status": status, "budget_status": s1["status"]}


def test(args) -> int:
    host = _host()
    logs = _logs(args, "test")
    stamp = _release("test")
    steps, problems, data = [], [], {"bazel": {}, "smoke": {}, "release": stamp}
    before = host_conditions()
    for name, target in BAZEL_TARGETS.items():
        bep = logs / f"bep-{name}.json"
        steps.append(timed(f"bazel-test-{name}", BAZEL_TEST + [f"--build_event_json_file={bep}", target], REPO,
                           logs / f"bazel-test-{name}.log"))
        summary = bep_summary(bep.read_text(encoding="utf-8") if bep.is_file() else "")
        data["bazel"][name] = {"tests": summary, "passed": sum(s == "PASSED" for s in summary.values())}
        problems += bep_problems(name, steps[-1].exit_code, summary)
    code, out = capture(["readelf", "-p", ".comment", str(REPO / BAZEL_COMPILED)])
    data["bazel_compilers"] = artifacts.parse_comment(out) if code == 0 else [f"readelf exit {code}"]
    for iface in INTERFACES:
        log = logs / f"smoke-{iface.replace('/', '-')}.log"
        steps.append(timed(f"smoke-{iface}", SMOKE + ["--interface", iface], REPO, log))
        summary = smoke_summary(log.read_text(encoding="utf-8", errors="replace"))
        data["smoke"][iface] = {m: {"passed": len(s["passed"]), "failed": s["failed"], "build_failed": s["build_failed"]}
                                for m, s in summary.items()}
        problems += smoke_problems(iface, steps[-1].exit_code, summary)
    data.update(commands=[s.as_dict() for s in steps], host_before=before, host_after=host_conditions(),
                problems=problems)
    for p in problems:
        print(f"FAIL {p}")
    code = 1 if problems else 0
    _record(args, "test", code, host, data)
    return code


def _shown(path: Path) -> str:
    return path.relative_to(REPO).as_posix() if path.is_relative_to(REPO) else str(path)


def bench_cmd(args) -> int:
    host = _host()
    ctx = Ctx(root=REPO)
    cfg = ctx.toml(bench.CONFIG)
    errors = bench.config_problems(cfg)
    if errors:
        raise GateError("; ".join(errors))
    if bench.host_model() != cfg["runner"]["cpu_model"]:
        raise GateError(f"the pinning in {bench.CONFIG} is for {cfg['runner']['cpu_model']}, this host is "
                        f"{bench.host_model() or 'unknown'}")
    if args.cells and not args.results:
        raise GateError("--cells runs part of the grid; give --results FILE so the gate's entry is kept")
    a = Path(args.a).resolve() if args.a else REPO / "__release_lnx"
    b = Path(args.b).resolve() if args.b else a
    for tree in {a, b}:
        if not (tree / "daal/latest/lib/intel64/libonedal_core.so").exists():
            raise GateError(f"no release in {tree}; run x build first")
    stamp = _release("bench") if a == REPO / "__release_lnx" else None
    trees = {k: {"path": _shown(t), "libraries": _lib_digests(t / "daal/latest/lib/intel64")} for k, t in (("a", a), ("b", b))}
    aa = a == b
    todo = [c for c in bench.cells(cfg) if not args.cells or fnmatch.fnmatch(c["name"], args.cells)]
    if not todo:
        raise GateError(f"no cell matches {args.cells}")
    logs = _logs(args, "bench")
    start = time.monotonic()
    driver_a, steps = bench.build_driver(a, REPO / "__work_t0" / "bench" / "a", logs, "a")
    driver_b = driver_a
    if not aa:
        driver_b, more = bench.build_driver(b, REPO / "__work_t0" / "bench" / "b", logs, "b")
        steps += more
    stage = _stage(ctx.budgets(), args.stage)
    protocol = dict(cfg["protocol"])
    if not aa:
        # An A/B run takes repetitions, confidence and margin from the stage; the A/A run checks the harness.
        bad = [k for k in ("perf_repetitions", "perf_confidence", "perf_margin_pct")
               if not isinstance(stage.get(k), (int, float)) or isinstance(stage.get(k), bool)]
        if bad:
            raise GateError(f"[stages.{args.stage}] {', '.join(bad)} must be numbers for an A/B run")
        protocol.update(pairs=int(stage["perf_repetitions"]), confidence=stage["perf_confidence"])
        print(f"x bench: A/B under [stages.{args.stage}], status {stage['status']}"
              + ("" if stage["status"] == "frozen" else " (not frozen: the owner has not approved these budgets)"))
    pairs = protocol["pairs"]
    print(f"x bench: {'A/A' if aa else 'A/B'}, {len(todo)} cells x {pairs} pairs; runs in {logs / 'runs.jsonl'}")
    before = host_conditions()
    mkl = bench.mkl_isa_lines(driver_a, cfg)
    dispatch = bench.dispatch_lines(driver_a, cfg)
    for m in bench.dispatch_mismatches(dispatch):
        print(f"NOTE ISA request not honored by the oneDAL dispatch: {m}")
    rec = bench.run_pairs(driver_a, driver_b, cfg, todo, logs / "runs.jsonl", pairs)
    summary, problems = bench.summarize(rec, protocol, aa, stage.get("perf_margin_pct"))
    if args.cells:
        problems.append(f"--cells {args.cells}: {len(todo)} of {len(bench.cells(cfg))} cells, not the gate")
    for p in problems:
        print(f"FAIL {p}")
    code = 1 if problems else 0
    data = {"mode": "A/A" if aa else "A/B", "trees": trees, "release": stamp, "config": bench.CONFIG,
            "config_sha256": bench.sha256_file(REPO / bench.CONFIG), "protocol": protocol,
            "stage": {"name": args.stage, **stage} if not aa else None, "driver_build": steps,
            "mkl_isa": mkl, "kernel_dispatch": dispatch, "dispatch_mismatches": bench.dispatch_mismatches(dispatch),
            "host_before": before, "host_after": host_conditions(),
            "wall_s": round(time.monotonic() - start, 1), "cells": summary, "problems": problems}
    _record(args, "bench", code, host, data)
    return code
