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
dev/gates/results/T0.json (first as a failure, at the end the outcome) and their logs under
__work_t0/logs/. The decision rules (refusal, test
counts, the comparison with the baseline, the benchmark statistics) are functions the fixtures of
`t0_verbs`, `identity` and `bench_stats` run on recorded inputs.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import shutil
import statistics
import time
from pathlib import Path

from . import artifacts, bench, preflight, results
from .core import REPO, Ctx, GateError, sha256_text
from .measure import capture, host_conditions, timed
from .stats import number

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


def _outputs_problem(opt: str, value: str | None, home: str) -> str | None:
    """A --results or --logs path that lies in the work tree outside home (dev/gates/results/ for results,
    __work_t0/ for logs), as given or with its symlinks followed: it would make the tree differ from
    HEAD, or sit where x build deletes (__work, __release_lnx)."""
    if not value:
        return None
    repo = Path(os.path.realpath(REPO))
    for path in (Path(os.path.abspath(value)), Path(os.path.realpath(value))):
        if path.is_relative_to(repo) and not path.is_relative_to(repo / home):
            return f"{opt} {value} is in the work tree outside {home}/; give a path there or outside the tree"
    return None


def _started(args, gate: str, host: dict) -> None:
    """Replace the gate's entry with a failure before the verb does anything else (first refusing a
    --results path it must not write), so a verb that stops early, refused or broken, leaves exit 1 and
    no older result; then refuse an unusable --logs. The verb's last step writes its outcome."""
    bad = _outputs_problem("--results", args.results, results.RESULTS)
    if bad:
        raise GateError(bad)
    results.record("T0", gate, 1, _toolchain(host), {"state": "started; this entry stays if the verb stops early"},
                   Path(args.results) if args.results else None)
    bad = _outputs_problem("--logs", args.logs, "__work_t0")
    if bad:
        raise GateError(bad)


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
GATE_OUTPUTS = (results.RESULTS, results.BASELINES)


def tree_state(repo: Path = REPO) -> dict:
    """HEAD and the entries of `git status --porcelain`: tracked files that differ from HEAD and untracked
    files; ignored files and the gates' outputs (results, baselines) do not count."""
    excl = [f":(exclude){d}" for d in GATE_OUTPUTS]
    code, out = capture(["git", "status", "--porcelain", "--untracked-files=all", "--", ".", *excl], cwd=repo,
                        stdout_only=True)
    if code != 0:
        raise GateError(f"git status failed in {repo}: {out.strip()[:200]}")
    return {"sha": capture(["git", "rev-parse", "HEAD"], cwd=repo, stdout_only=True)[1].strip(),
            "changes": sorted(out.splitlines())}


def _lib_digests(libdir: Path) -> dict:
    """sha256 of the file each library name in libdir resolves to (symlinks followed); "missing" for a
    dangling symlink."""
    return {p.name: artifacts.sha256_file(p) if p.exists() else "missing" for p in sorted(libdir.glob("lib*"))}


def _listed(changes: list[str]) -> str:
    return ", ".join(changes[:5]) + (f" and {len(changes) - 5} more" if len(changes) > 5 else "")


def release_problems(stamp: dict | None, state: dict, digests: dict) -> list[str]:
    """Why the Make release in the tree is not the one x build made from this commit and a clean tree: no
    stamp, another commit, a tree that was not clean at the build or is not clean now (tree_state), or a
    library whose content changed."""
    if not stamp:
        return [f"no {STAMP}: the release was not built by x build; run x build"]
    out = []
    if stamp.get("sha") != state["sha"]:
        out.append(f"the release was built at {stamp.get('sha')}, the tree is at {state['sha']}; run x build")
    if stamp.get("changes") != []:
        out.append(f"the release was built from a tree that differs from its commit "
                   f"({_listed(stamp.get('changes') or ['unknown'])}); commit or remove the changes and run x build")
    if state["changes"]:
        out.append(f"the tree differs from HEAD ({_listed(state['changes'])}); a release is tested only from a clean tree")
    changed = sorted(k for k in set(stamp.get("libraries", {})) | set(digests)
                     if stamp.get("libraries", {}).get(k) != digests.get(k))
    if changed:
        out.append(f"libraries changed since x build: {', '.join(changed)}")
    return out


def _release(verb: str) -> dict:
    stamp_path = REPO / STAMP
    stamp = json.loads(stamp_path.read_text(encoding="utf-8")) if stamp_path.is_file() else None
    problems = release_problems(stamp, tree_state(), _lib_digests(REPO / artifacts.MAKE_LIBDIR))
    if problems:
        raise GateError(f"x {verb} tests the release x build made from this tree: " + "; ".join(problems))
    return stamp


def reproducibility_problems(name: str, first: tuple, later: tuple) -> tuple[list[str], list[str]]:
    """Two clean builds of one tree: artifacts.compare with no size growth allowed, plus any normalized
    size that shrank; files that differ are notes (the builds are not bit-identical)."""
    problems, notes = artifacts.compare(name, first[0], later[0], first[1], later[1], 0)
    for kind in ("shared", "static"):
        for lib in sorted(set(first[0][kind]) & set(later[0][kind])):
            a, b = first[0][kind][lib]["normalized_bytes"], later[0][kind][lib]["normalized_bytes"]
            if b < a:
                problems.append(f"{name}/{lib}: normalized size {a} -> {b}")
    return problems, notes


def build(args) -> int:
    host = _host()
    gate = "baseline" if args.record_baseline else "build"
    _started(args, gate, host)
    logs = _logs(args, "build")
    s1 = _stage(Ctx(root=REPO).budgets(), "S1")
    if not args.record_baseline and not (REPO / artifacts.BASELINE).is_file():
        raise GateError(f"no {artifacts.BASELINE}; record it with x build --record-baseline")
    jobs = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1  # $(nproc)
    steps, reps, abi = [], [], {"self": {}, "reproducible": {}, "baseline": {}}
    problems: list[str] = []
    data: dict = {"jobs": jobs, "repeat": args.repeat, "budgets_S1": s1, "host_before": host_conditions()}
    baseline = None if args.record_baseline else artifacts.read_baseline(REPO)
    try:
        for i in range(1, args.repeat + 1):
            for d in ("__work", "__release_lnx"):
                shutil.rmtree(REPO / d, ignore_errors=True)
            before = tree_state()
            steps.append(timed(f"make-{i}", MAKE + [f"-j{jobs}"], REPO, logs / f"make-{i}.log"))
            if steps[-1].exit_code != 0:
                break
            mk = artifacts.describe(REPO / artifacts.MAKE_LIBDIR)
            (REPO / STAMP).parent.mkdir(parents=True, exist_ok=True)
            stamp = {**before, "libraries": _lib_digests(REPO / artifacts.MAKE_LIBDIR)}
            if tree_state() != before:
                stamp["changes"] = before["changes"] + ["(the tree changed during the build)"]
            (REPO / STAMP).write_text(json.dumps(stamp, indent=1) + "\n", encoding="utf-8")
            if stamp["changes"]:
                print(f"x build: the tree differs from HEAD ({_listed(stamp['changes'])}); x test and x bench "
                      "will not take this release")
            problems += _abi_checks(i, mk[0], logs, abi, baseline is not None)
            # A clean Bazel build: no outputs and a new server; the downloaded repositories stay.
            steps.append(timed(f"bazel-clean-{i}", ["bazel", "clean"], REPO, logs / f"bazel-{i}.log"))
            steps.append(timed(f"bazel-shutdown-{i}", ["bazel", "shutdown"], REPO, logs / f"bazel-{i}.log"))
            code, out = capture(["bazel", "info", "server_pid"], cwd=REPO, stdout_only=True)
            pid = int(out.strip()) if code == 0 and out.strip().isdigit() else None
            steps.append(timed(f"bazel-{i}", BAZEL_RELEASE, REPO, logs / f"bazel-{i}.log", roots=(pid,) if pid else ()))
            if steps[-1].exit_code != 0:
                break
            reps.append({"make": mk, "bazel": artifacts.describe(REPO / artifacts.BAZEL_LIBDIR)})
    except GateError as e:
        data.update(error=str(e), commands=[s.as_dict() for s in steps], host_after=host_conditions())
        _record(args, gate, 1, host, data)
        raise
    problems = step_problems(steps) + problems
    walls = {t: [s.wall_s for s in steps if re.fullmatch(t + r"-\d+", s.name) and s.exit_code == 0]
             for t in ("make", "bazel")}
    data.update(commands=[s.as_dict() for s in steps], wall_s={t: _stat(w) for t, w in walls.items()},
                host_after=host_conditions(), abidiff_status=abi)
    if len(reps) == args.repeat:
        last = reps[-1]
        repro = {"problems": [], "notes": []}
        for k, rep in enumerate(reps[1:], 2):
            for t in ("make", "bazel"):
                p, n = reproducibility_problems(f"{t} 1 vs {k}", reps[0][t], rep[t])
                repro["problems"] += p
                repro["notes"] += n
        problems += repro["problems"]
        data["reproducible"] = repro
        data["make_vs_bazel"] = artifacts.compare("make vs bazel", last["make"][0], last["bazel"][0],
                                                  last["make"][1], last["bazel"][1], 0)
        data["libraries"] = {t: {lib: {k: v[k] for k in ("export_count", "soname", "needed", "normalized_bytes",
                                                         "file_bytes", "global_symbols", "comment") if k in v}
                                     for kind in ("shared", "static") for lib, v in last[t][0][kind].items()}
                             for t in ("make", "bazel")}
        if args.record_baseline and problems:
            data["baseline"] = {"mode": "not written", "path": artifacts.BASELINE}
            print(f"x build: {artifacts.BASELINE} not written: the builds have problems")
        elif args.record_baseline:
            _write_baseline(last, walls, host, data["host_before"], logs / f"abi-{args.repeat}")
            data["baseline"] = {"mode": "recorded", "path": artifacts.BASELINE}
        else:
            data["baseline"] = _compare_baseline(baseline, reps, walls, s1)
            problems += data["baseline"]["problems"]
            print(f"x build: every build compared with {artifacts.BASELINE} under [stages.S1], status {s1['status']}"
                  + ("" if s1["status"] == "frozen" else " (not frozen: the owner has not approved these budgets)"))
    elif args.record_baseline:
        data["baseline"] = {"mode": "not written", "path": artifacts.BASELINE}
    data["problems"] = problems
    for p in problems:
        print(f"FAIL {p}")
    code = 1 if problems else 0
    _record(args, gate, code, host, data)
    return code


def _abi_checks(i: int, tree: dict, logs: Path, abi: dict, against_baseline: bool) -> list[str]:
    """abidw corpus of each Make shared library of build i; abidiff of the corpus against the library
    (self-check), against build 1's corpus, and against the baseline's corpus when comparing."""
    problems = []
    for lib in tree["shared"]:
        path, corpus = REPO / artifacts.MAKE_LIBDIR / lib, logs / f"abi-{i}" / f"{lib}.abi"
        _abidw(path, corpus)
        pairs = [("self", f"{i}/{lib}", corpus, path)]
        if i > 1:
            pairs.append(("reproducible", f"1-{i}/{lib}", logs / "abi-1" / f"{lib}.abi", corpus))
        if against_baseline:
            pairs.append(("baseline", f"{i}/{lib}", REPO / artifacts.BASELINE_DIR / "abi" / f"{lib}.abi", corpus))
        for kind, key, old, new in pairs:
            code, out = capture(["abidiff", "--no-show-locs", str(old), str(new)])
            abi[kind][key] = code
            problems += [p for p in [abi_problem(f"{kind} {key}", code, out)] if p]
    return problems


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


def _compare_baseline(baseline: tuple, reps: list[dict], walls: dict, s1: dict) -> dict:
    """Every build of this run against the baseline (S1 budgets), and the mean clean build time against
    the baseline's; abidiff against the baseline's corpora ran with each build (_abi_checks)."""
    manifest, exports = baseline
    problems, notes = [], []
    for k, rep in enumerate(reps, 1):
        for t in ("make", "bazel"):
            p, n = artifacts.compare(f"{t} {k}", manifest["trees"][t], rep[t][0], exports[t], rep[t][1],
                                     s1.get("size_growth_pct"))
            problems += p
            notes += n
    for t in ("make", "bazel"):
        bt = artifacts.build_time_problem(t, manifest["build_wall_s"][t], walls[t], s1.get("build_time_growth_pct"))
        problems += [bt] if bt else []
    return {"mode": "compared", "sha": manifest.get("sha"), "problems": problems, "notes": notes,
            "budget_status": s1["status"]}


def test(args) -> int:
    host = _host()
    _started(args, "test", host)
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
    if args.cells and not args.results:
        raise GateError("--cells runs part of the grid; give --results FILE so the gate's entry is kept")
    # A/A without --b; with --b an A/B run, refused below if both arms map the same libraries.
    aa = not args.b
    gate = "bench" if aa else f"bench-ab-{args.stage}"
    _started(args, gate, host)
    a = Path(args.a).resolve() if args.a else REPO / "__release_lnx"
    b = Path(args.b).resolve() if args.b else a
    ctx = Ctx(root=REPO)
    cfg = ctx.toml(bench.CONFIG)
    errors = bench.config_problems(cfg)
    if errors:
        raise GateError("; ".join(errors))
    if bench.host_model() != cfg["runner"]["cpu_model"]:
        raise GateError(f"the pinning in {bench.CONFIG} is for {cfg['runner']['cpu_model']}, this host is "
                        f"{bench.host_model() or 'unknown'}")
    for tree in {a, b}:
        if not (tree / "daal/latest/lib/intel64/libonedal_core.so").exists():
            raise GateError(f"no release in {tree}; run x build first")
    stage = _stage(ctx.budgets(), args.stage)
    protocol = dict(cfg["protocol"])
    if not aa:
        # An A/B run takes repetitions (all of them: pairs_by_threads is the A/A's), confidence and margin
        # from the stage; the A/A run checks the harness.
        bad = [k for k in ("perf_repetitions", "perf_confidence", "perf_margin_pct") if not number(stage.get(k))]
        if bad:
            raise GateError(f"[stages.{args.stage}] {', '.join(bad)} must be finite numbers for an A/B run")
        protocol = bench.ab_protocol(protocol, stage)
        print(f"x bench: A/B under [stages.{args.stage}], status {stage['status']}"
              + ("" if stage["status"] == "frozen" else " (not frozen: the owner has not approved these budgets)"))
    grid = bench.cells(cfg)
    pend, reason = bench.pending(cfg)
    skipped = [c["name"] for c in grid if c["isa"] in pend]
    todo = [c for c in grid if c["isa"] not in pend and (not args.cells or fnmatch.fnmatch(c["name"], args.cells))]
    if not todo:
        raise GateError(f"no measured cell matches {args.cells}")
    if skipped:
        print(f"x bench: {len(skipped)} of {len(grid)} cells (ISA {', '.join(sorted(pend))}) not measured: {reason}; "
              "they are no part of this gate")
    logs = _logs(args, "bench")
    start = time.monotonic()
    data: dict = {"mode": "A/A" if aa else "A/B", "config": bench.CONFIG,
                  "config_sha256": sha256_text(ctx.text(bench.CONFIG)), "protocol": protocol,
                  "stage": {"name": args.stage, **stage} if not aa else None, "host_before": host_conditions(),
                  "not_measured": {"isas": sorted(pend), "reason": reason, "cells": skipped, "dispatch": []}}
    rec: dict = {}
    try:
        data["release"] = _release("bench") if a == REPO / "__release_lnx" else None
        data["trees"] = {k: {"path": _shown(t), "libraries": _lib_digests(t / "daal/latest/lib/intel64")}
                         for k, t in (("a", a), ("b", b))}
        arm_a, data["driver_build"] = bench.build_driver(a, REPO / "__work_t0" / "bench" / "a", logs, "a")
        arm_b = arm_a
        if not aa:
            arm_b, more = bench.build_driver(b, REPO / "__work_t0" / "bench" / "b", logs, "b")
            data["driver_build"] += more
        for arm in [arm_a] if aa else [arm_a, arm_b]:
            arm["files"] = bench.arm_libraries(arm, cfg)
        data["loaded"] = {k: {f: artifacts.sha256_file(Path(f)) for f in arm["files"]} for k, arm in (("a", arm_a), ("b", arm_b))}
        same = None if aa else bench.arms_problem(a, b, list(data["loaded"]["a"].values()),
                                                  list(data["loaded"]["b"].values()))
        if same:
            raise GateError(same)
        print(f"x bench: {data['mode']}, {len(todo)} cells, {sum(bench.cell_pairs(protocol, c) for c in todo)} pairs "
              f"({protocol['pairs']} per cell, pairs_by_threads {protocol.get('pairs_by_threads', {})}); "
              f"runs in {logs / 'runs.jsonl'}")
        data["mkl_isa"] = bench.mkl_isa_lines(arm_a, cfg)
        data["kernel_dispatch"] = {arm["tag"]: bench.dispatch_lines(arm, cfg) for arm in ([arm_a] if aa else [arm_a, arm_b])}
        problems = []
        for tag, lines in data["kernel_dispatch"].items():
            bad, notes = bench.dispatch_problems(lines, pend)
            problems += [f"ISA not honored ({tag}): {m}" for m in bad]
            data["not_measured"]["dispatch"] += [f"({tag}) {m}" for m in notes]
        for m in data["not_measured"]["dispatch"]:
            print(f"note: not measured: {reason}: {m}")
        bench.run_pairs(arm_a, arm_b, cfg, todo, logs / "runs.jsonl", protocol, rec)
    except GateError as e:
        data.update(error=str(e), cells_started=len(rec), host_after=host_conditions(),
                    wall_s=round(time.monotonic() - start, 1))
        _record(args, gate, 1, host, data)
        raise
    summary, cell_problems = bench.summarize(rec, protocol, aa, stage.get("perf_margin_pct"))
    problems += cell_problems
    if args.cells:
        problems.append(f"--cells {args.cells}: {len(todo)} of {len(grid) - len(skipped)} measured cells, not the gate")
    for p in problems:
        print(f"FAIL {p}")
    code = 1 if problems else 0
    data.update(host_after=host_conditions(), wall_s=round(time.monotonic() - start, 1), cells=summary, problems=problems)
    _record(args, gate, code, host, data)
    return code
