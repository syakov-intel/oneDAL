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
"""`x build`, `x test`, `x bench` of tracer T0 (dev/rust-migration/tracers/T0.md); `--rust` adds T1's
Rust backend (xlib/t1.py).

They run in the environment they are given (T0.md: `source /opt/intel/oneapi/setvars.sh`) and share
one rule (`run`): before anything else the gate's entry of dev/gates/results/<tracer>.json, the tracer
in progress (results.CURRENT; with --scratch: __work_t0/scratch/<tracer>.json, which no gate reads)
becomes `started`, exit 1; a verb that
returns writes its outcome, one that raises writes `failed` with the error (SIGINT, SIGTERM and SIGHUP
raise too, and exit 1), one that is killed leaves `started`. So no older result of the gate outlives
a run. Logs go to __work_t0/logs/. The decision
rules (refusal, test counts, the comparison with the baseline, the benchmark statistics) are
functions the fixtures of `t0_verbs`, `identity` and `bench_stats` run on recorded inputs.
"""

from __future__ import annotations

import fnmatch
import json
import os
import platform
import re
import shlex
import shutil
import signal
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import artifacts, bench, preflight, results, t1
from .core import REPO, Ctx, GateError
from .measure import capture, host_conditions, timed

MAKE = ["make", "-f", "makefile", "daal", "oneapi_c", "PLAT=lnx32e"]
BAZEL_RELEASE = ["bazel", "build", "//:release", "--release_dpc=false"]
BAZEL_TEST = ["bazel", "test", "--config=host", "--cpu=avx2", "--test_output=errors"]
# The flag of the Rust backend (ADR 0005), given either way, so that no environment or rc file sets it.
RUST_FLAG = {"make": {True: "RUST_BACKEND=yes", False: "RUST_BACKEND=no"},
             "bazel": {True: "--rust_backend=true", False: "--rust_backend=false"}}
BAZEL_TARGETS = {"covariance": "//cpp/oneapi/dal/algo/covariance:tests", "pca": "//cpp/oneapi/dal/algo/pca:tests",
                 "dispatcher": "//cpp/oneapi/dal:private_tests"}  # the test of deviation 7d0de1b70 (pin.toml)
BAZEL_COMPILED = "bazel-bin/cpp/oneapi/dal/algo/covariance/test_batch_host"
SMOKE = [".ci/scripts/test.sh", "--test-kind", "examples", "--build-dir", "__release_lnx", "--compiler", "icx",
         "--build-system", "cmake"]
INTERFACES = ("daal/cpp", "oneapi/cpp")
LINK_MODES = ("static", "dynamic")
LOGS = "__work_t0/logs"
STARTED = "started; this entry stays if the run stops before it records its outcome"


@dataclass
class Run:
    """What a verb leaves for its entry: the toolchain (the host's once probed) and its data so far."""
    toolchain: dict
    data: dict = field(default_factory=dict)


def gate_of(args) -> str:
    """The gate a verb's run is the entry of: baseline or build, test, bench (A/A) or bench-ab-<stage>;
    build-rust and test-rust with the Rust backend."""
    rust = "-rust" if getattr(args, "rust", False) else ""
    if args.verb == "build":
        return "baseline" if args.record_baseline else "build" + rust
    if args.verb == "bench":
        return f"bench-ab-{args.stage}" if args.b else "bench"
    return args.verb + rust


class Stopped(Exception):
    """A signal that ends a run: recorded as its failure, exit 1."""


def _stop(signum, _frame):
    raise Stopped(f"signal {signum}")


SIGNALS = [getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, n)]


def run(args) -> int:
    """Run x build, x test or x bench under the one rule of this module's docstring."""
    gate, r, repo, name = gate_of(args), Run({"python": platform.python_version()}), REPO, results.CURRENT
    before = {s: signal.signal(s, _stop) for s in SIGNALS}
    try:
        results.record(name, gate, "started", r.toolchain, {"state": STARTED}, args.scratch, repo)
        code = {"build": build, "test": test, "bench": bench_cmd}[args.verb](args, r)
        path = results.record(name, gate, "passed" if code == 0 else "failed", r.toolchain, r.data, args.scratch, repo)
    except BaseException as e:
        try:
            path = results.record(name, gate, "failed", r.toolchain, {**r.data, "error": f"{type(e).__name__}: {e}"},
                                  args.scratch, repo)
            print(f"results: {path} (gate {gate}, failed)")
        except Exception as e2:  # noqa: BLE001
            print(f"x {args.verb}: no failure entry ({e2}); the started entry stays", file=sys.stderr)
        if not isinstance(e, (Stopped, KeyboardInterrupt)):
            raise
        print(f"x {args.verb}: stopped ({type(e).__name__}: {e})", file=sys.stderr)
        return 1
    finally:
        for s, h in before.items():
            signal.signal(s, h)
    print(f"results: {path} (gate {gate}, exit {code})")
    return code


def refusal(host: dict) -> list[str]:
    """The T0 preflight rows a host misses; any of them makes x build, x test and x bench refuse."""
    return [f"missing: {r.item} ({r.found})" for r in preflight.evaluate(host) if r.need == "T0" and not r.ok]


def _host(r: Run) -> dict:
    host = preflight.probe()
    missing = refusal(host)
    if missing:
        raise GateError("this host fails the T0 preflight (python dev/gates/tools/t0_preflight.py), so nothing "
                        "ran:\n  " + "\n  ".join(missing))
    r.toolchain = _toolchain(host)
    return host


def _toolchain(host: dict) -> dict:
    rows = preflight.evaluate(host)
    return preflight.results_entry(host, rows, preflight.exit_code(rows))["toolchain"]


def _logs(verb: str) -> Path:
    d = REPO / LOGS / f"{verb}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    d.mkdir(parents=True, exist_ok=True)
    return d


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


def release_problems(stamp: dict | None, state: dict, digests: dict, rust: bool = False) -> list[str]:
    """Why the Make release in the tree is not the one x build made from this commit and a clean tree: no
    stamp, another commit, a tree that was not clean at the build or is not clean now (tree_state), a
    library whose content changed, or the Rust backend on where it is off or the reverse."""
    if not stamp:
        return [f"no {STAMP}: the release was not built by x build; run x build"]
    out = []
    if bool(stamp.get("rust_backend")) != rust:
        out.append(f"the release was built with the Rust backend {'on' if stamp.get('rust_backend') else 'off'}; "
                   f"run x build{' --rust' if rust else ''}")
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


def baseline_tree_problems(builds: list[dict]) -> list[str]:
    """Why builds may not become the baseline: build i (its tree_state at the start: `sha`, `changes`, plus a
    note if the state changed by its end) differed from HEAD, or was built at another commit than build 1.
    The manifest's sha is that one commit, which x check pin reads."""
    out = []
    for i, b in enumerate(builds, 1):
        if b["changes"]:
            out.append(f"build {i}: the tree differs from HEAD ({_listed(b['changes'])}); a baseline is recorded "
                       "only from a clean tree, so that its sha is the commit it measured")
        if b["sha"] != builds[0]["sha"]:
            out.append(f"build {i}: built at {b['sha']}, build 1 at {builds[0]['sha']}; a baseline measures one commit")
    return out


def _release(verb: str, rust: bool = False) -> dict:
    stamp_path = REPO / STAMP
    stamp = json.loads(stamp_path.read_text(encoding="utf-8")) if stamp_path.is_file() else None
    problems = release_problems(stamp, tree_state(), _lib_digests(REPO / artifacts.MAKE_LIBDIR), rust)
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


def _timed(steps: list, data: dict, *args, **kwargs):
    """measure.timed, the step also added to data["commands"] at once, so a run that raises records it."""
    steps.append(timed(*args, **kwargs))
    data.setdefault("commands", []).append(steps[-1].as_dict())
    return steps[-1]


def build(args, r: Run) -> int:
    if args.repeat < 1:
        raise GateError("--repeat must be at least 1")
    rust = args.rust
    if rust and args.record_baseline:
        raise GateError("the baseline is of the build without the Rust backend; drop --rust")
    host = _host(r)
    logs = _logs("build-rust" if rust else "build")
    # The Rust backend is S2 (coexistence, ADR 0005); without it the build is S1 and must equal the baseline.
    stage_name = "S2" if rust else "S1"
    s1 = _stage(Ctx(root=REPO).budgets(), stage_name)
    if not args.record_baseline and not (REPO / artifacts.BASELINE).is_file():
        raise GateError(f"no {artifacts.BASELINE}; record it with x build --record-baseline")
    jobs = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1  # $(nproc)
    steps, reps, dirty, abi = [], [], [], {"self": {}, "reproducible": {}, "baseline": {}}
    problems: list[str] = []
    data = r.data
    data.update({"jobs": jobs, "repeat": args.repeat, f"budgets_{stage_name}": s1, "rust_backend": rust,
                 "host_before": host_conditions(), "abidiff_status": abi})
    env, rust_steps, builds, want = _build_env(rust, logs, data, problems)
    make_cmd = MAKE + [RUST_FLAG["make"][rust]]
    bazel_cmd = BAZEL_RELEASE + [RUST_FLAG["bazel"][rust]]
    baseline = None if args.record_baseline else artifacts.read_baseline(REPO)
    for i in range(1, args.repeat + 1):
        for d in ("__work", "__release_lnx"):
            shutil.rmtree(REPO / d, ignore_errors=True)
        before = tree_state()
        if _timed(steps, data, f"make-{i}", make_cmd + [f"-j{jobs}"], REPO, logs / f"make-{i}.log",
                  env=env).exit_code != 0:
            break
        mk = artifacts.describe(REPO / artifacts.MAKE_LIBDIR)
        (REPO / STAMP).parent.mkdir(parents=True, exist_ok=True)
        stamp = {**before, "rust_backend": rust, "libraries": _lib_digests(REPO / artifacts.MAKE_LIBDIR)}
        if tree_state() != before:
            stamp["changes"] = before["changes"] + ["(the tree changed during the build)"]
        (REPO / STAMP).write_text(json.dumps(stamp, indent=1) + "\n", encoding="utf-8")
        if stamp["changes"]:
            print(f"x build: the tree differs from HEAD ({_listed(stamp['changes'])}); x test and x bench "
                  "will not take this release")
        problems += _abi_checks(i, mk[0], logs, abi, baseline is not None)
        # A clean Bazel build: no outputs and a new server; the downloaded repositories stay.
        _timed(steps, data, f"bazel-clean-{i}", ["bazel", "clean"], REPO, logs / f"bazel-{i}.log", env=env)
        _timed(steps, data, f"bazel-shutdown-{i}", ["bazel", "shutdown"], REPO, logs / f"bazel-{i}.log", env=env)
        code, out = capture(["bazel", "info", "server_pid"], cwd=REPO, env=env, stdout_only=True)
        pid = int(out.strip()) if code == 0 and out.strip().isdigit() else None
        if _timed(steps, data, f"bazel-{i}", bazel_cmd, REPO, logs / f"bazel-{i}.log", env=env,
                  roots=(pid,) if pid else ()).exit_code != 0:
            break
        if rust:
            builds.append(t1.build_facts(REPO))
        reps.append({"make": mk, "bazel": artifacts.describe(REPO / artifacts.BAZEL_LIBDIR)})
        dirty.append({"sha": before["sha"], "changes": stamp["changes"] + (
            ["(the tree changed during the Bazel build)"] if tree_state() != before else [])})
    problems = step_problems(steps) + problems + (baseline_tree_problems(dirty) if args.record_baseline else [])
    problems += [] if rust else t1.ran_problems(REPO / t1.STUBS)
    walls = {t: [s.wall_s for s in steps if re.fullmatch(t + r"-\d+", s.name) and s.exit_code == 0]
             for t in ("make", "bazel")}
    data.update(wall_s={t: _stat(w) for t, w in walls.items()}, host_after=host_conditions())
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
            _write_baseline(last, walls, host, data["host_before"], logs / f"abi-{args.repeat}", dirty[0]["sha"])
            data["baseline"] = {"mode": "recorded", "path": artifacts.BASELINE}
        else:
            added = {t1.CORE_ARCHIVE: [f"{s} T" for s in want]} if rust else None
            data["baseline"] = _compare_baseline(baseline, reps, walls, s1, added)
            problems += data["baseline"]["problems"]
            print(f"x build: every build compared with {artifacts.BASELINE} under [stages.{stage_name}], status "
                  f"{s1['status']}" + ("" if s1["status"] == "frozen" else
                                        " (not frozen: the owner has not approved these budgets)"))
        if rust:
            problems += _rust_checks(baseline, builds, want, data) + _flag_switch(jobs, logs, data, want)
    elif args.record_baseline:
        data["baseline"] = {"mode": "not written", "path": artifacts.BASELINE}
    data["problems"] = problems
    for p in problems:
        print(f"FAIL {p}")
    return 1 if problems else 0


def _text(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace") if Path(path).is_file() else ""


def _no_rust(data: dict) -> dict:
    """This process's environment for runs that may use no Rust toolchain (t1.no_rust_env); after them,
    t1.ran_problems lists any call of a Rust tool."""
    data["no_rust"] = {"stubs": t1.STUBS, "tools": list(t1.RUST_TOOLS)}
    return t1.no_rust_env(dict(os.environ), REPO / t1.STUBS)


def _build_env(rust: bool, logs: Path, data: dict, problems: list) -> tuple[dict, list, list, list[str]]:
    """(the builds' environment, the Rust tool steps, the list for each build's facts, the declared
    symbols). Without the Rust backend every Rust tool in PATH is a stub that fails and logs its call;
    with it the pinned toolchain must be there, and rustfmt and clippy-driver run first."""
    if not rust:
        return _no_rust(data), [], [], []
    env = dict(os.environ)
    pin, missing = t1.preflight(REPO, env)
    if missing:
        raise GateError("this host cannot build the Rust backend: " + "; ".join(missing))
    want = t1.declared((REPO / t1.HEADER).read_text(encoding="utf-8"))
    renv, steps = t1.rust_env(env, pin), []
    data["rust"] = {"pin": pin, "declared": want}
    fmt = _timed(steps, data, "rustfmt", ["rustfmt", "--edition", "2024", "--check", *t1.rust_files(REPO)], REPO,
                 logs / "rustfmt.log", env=renv)
    problems += t1.tool_problems("rustfmt", fmt.exit_code, _text(fmt.log))
    lint_dir = REPO / "__work_t0" / "lint"
    lint_dir.mkdir(parents=True, exist_ok=True)
    lint = _timed(steps, data, "clippy", t1.lint_cmd(REPO, lint_dir), REPO, logs / "clippy.log", env=renv)
    problems += t1.tool_problems("clippy-driver", lint.exit_code, _text(lint.log))
    return env, steps, [], want


def _rust_checks(baseline: tuple, builds: list[dict], want: list[str], data: dict) -> list[str]:
    """T1's rules beyond the baseline comparison, on the facts of every build (t1.builds_problems)."""
    base = {t: baseline[0]["trees"][t]["static"][t1.CORE_ARCHIVE]["members"] for t in ("make", "bazel")}
    data["rust"]["builds"] = [{t: {"object": {k: f["object"][k] for k in ("path", "sha256", "missing") if k in f["object"]},
                                   "offsets": t1.shared_problems("", f["shared"]["symtab"], want)[1],
                                   "archive_members": len(f["members"])} for t, f in b.items()} for b in builds]
    return t1.builds_problems(builds, want, base)


def _flag_switch(jobs: int, logs: Path, data: dict, want: list[str]) -> list[str]:
    """Incremental Make builds of the clean flag-on tree, with no Rust toolchain while the flag is off:
    RUST_BACKEND=no for the core archive alone, then for the whole release, must run no Rust tool and
    leave no declared function in either core library; RUST_BACKEND=yes then must give back the clean
    build's libraries."""
    libdir, steps, off = REPO / artifacts.MAKE_LIBDIR, [], [RUST_FLAG["make"][False], f"-j{jobs}"]
    clean, env = _lib_digests(libdir), _no_rust(data)
    _timed(steps, data, "make-switch-off-archive", MAKE[:3] + [t1.WORK_CORE_ARCHIVE, "PLAT=lnx32e"] + off, REPO,
           logs / "make-switch-off-archive.log", env=env)
    _timed(steps, data, "make-switch-off", MAKE + off, REPO, logs / "make-switch-off.log", env=env)
    problems = step_problems(steps) + t1.ran_problems(REPO / t1.STUBS)
    if not problems:
        for lib in (t1.library(libdir, t1.CORE_SHARED), libdir / t1.CORE_ARCHIVE):
            code, out = capture(["nm", "-a", str(lib)], stdout_only=True)
            problems += t1.switch_problems(lib.name, code, out, want)
    _timed(steps, data, "make-switch-on", MAKE + [RUST_FLAG["make"][True], f"-j{jobs}"], REPO,
           logs / "make-switch-on.log")
    problems += step_problems(steps[2:]) + t1.restore_problems(clean, _lib_digests(libdir))
    data["rust"]["switch"] = {"problems": problems}
    return problems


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


def _write_baseline(last: dict, walls: dict, host: dict, conditions: dict, abi_dir: Path, head: str) -> None:
    """The baseline files from the last build; head is the one commit every build was verified at."""
    base_dir = REPO / artifacts.BASELINE_DIR
    shutil.rmtree(base_dir, ignore_errors=True)
    for t in ("make", "bazel"):
        artifacts.write_exports(REPO, t, last[t][1])
    (base_dir / "abi").mkdir(parents=True, exist_ok=True)
    for f in sorted(abi_dir.glob("*.abi")):
        (base_dir / "abi" / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    manifest = {"sha": head, "recorded_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "commands": {"make": " ".join(MAKE) + " -j<nproc>", "bazel": " ".join(BAZEL_RELEASE)},
                "libdirs": {"make": artifacts.MAKE_LIBDIR, "bazel": artifacts.BAZEL_LIBDIR},
                "host": {k: host.get(k) for k in ("os", "arch", "cpu_model", "cores", "ram_bytes")},
                "conditions": conditions, "toolchain": _toolchain(host),
                "build_wall_s": walls, "trees": {t: last[t][0] for t in ("make", "bazel")}}
    (REPO / artifacts.BASELINE).write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8",
                                           newline="\n")


def _compare_baseline(baseline: tuple, reps: list[dict], walls: dict, s1: dict, static_added: dict | None = None) -> dict:
    """Every build of this run against the baseline (the stage's budgets; with the Rust backend the core
    archive may add exactly its declared symbols), and the mean clean build time against the baseline's;
    abidiff against the baseline's corpora ran with each build (_abi_checks)."""
    manifest, exports = baseline
    problems, notes = [], []
    for k, rep in enumerate(reps, 1):
        for t in ("make", "bazel"):
            p, n = artifacts.compare(f"{t} {k}", manifest["trees"][t], rep[t][0], exports[t], rep[t][1],
                                     s1.get("size_growth_pct"), rep[t][2], static_added)
            problems += p
            notes += n
    for t in ("make", "bazel"):
        bt = artifacts.build_time_problem(t, manifest["build_wall_s"][t], walls[t], s1.get("build_time_growth_pct"))
        problems += [bt] if bt else []
    return {"mode": "compared", "sha": manifest.get("sha"), "problems": problems, "notes": notes,
            "budget_status": s1["status"]}


def test(args, r: Run) -> int:
    """The Bazel tests and the package smoke test; the packages' consumers run without a Rust toolchain.
    With --rust, on the release x build --rust made, also T1's consumers (t1.consumers)."""
    _host(r)
    rust = args.rust
    logs = _logs("test-rust" if rust else "test")
    steps, problems, data = [], [], r.data
    data.update(bazel={}, smoke={}, rust_backend=rust, release=_release("test", rust), host_before=host_conditions())
    clean = _no_rust(data)
    for name, target in BAZEL_TARGETS.items():
        bep = logs / f"bep-{name}.json"
        _timed(steps, data, f"bazel-test-{name}", BAZEL_TEST + [RUST_FLAG["bazel"][rust]] +
               [f"--build_event_json_file={bep}", target], REPO, logs / f"bazel-test-{name}.log")
        summary = bep_summary(bep.read_text(encoding="utf-8") if bep.is_file() else "")
        data["bazel"][name] = {"tests": summary, "passed": sum(s == "PASSED" for s in summary.values())}
        problems += bep_problems(name, steps[-1].exit_code, summary)
    code, out = capture(["readelf", "-p", ".comment", str(REPO / BAZEL_COMPILED)])
    data["bazel_compilers"] = artifacts.parse_comment(out) if code == 0 else [f"readelf exit {code}"]
    for iface in INTERFACES:
        log = logs / f"smoke-{iface.replace('/', '-')}.log"
        _timed(steps, data, f"smoke-{iface}", SMOKE + ["--interface", iface], REPO, log, env=clean)
        summary = smoke_summary(log.read_text(encoding="utf-8", errors="replace"))
        data["smoke"][iface] = {m: {"passed": len(s["passed"]), "failed": s["failed"], "build_failed": s["build_failed"]}
                                for m, s in summary.items()}
        problems += smoke_problems(iface, steps[-1].exit_code, summary)
    if rust:
        pin, missing = t1.preflight(REPO, dict(os.environ))
        if missing:
            raise GateError("this host cannot build T1's consumers: " + "; ".join(missing))
        libdir, want = REPO / artifacts.MAKE_LIBDIR, t1.declared((REPO / t1.HEADER).read_text(encoding="utf-8"))
        core = t1.library(libdir, t1.CORE_SHARED)
        p, offsets = t1.shared_problems(core.name, t1.tool(["readelf", "-sW", str(core)]), want)
        problems += p
        data["rust"] = {"pin": pin, "declared": want, "offsets": offsets}
        if t1.PROBED in offsets:
            problems += t1.consumers(REPO, libdir, logs, dict(os.environ), clean, pin, offsets, steps, data)
    problems += t1.ran_problems(REPO / t1.STUBS)
    data.update(host_after=host_conditions(), problems=problems)
    for p in problems:
        print(f"FAIL {p}")
    return 1 if problems else 0


def _aa_entry() -> dict | None:
    """The A/A entry (gate `bench`) of dev/gates/results/T0.json, whatever --scratch says; None if unreadable."""
    try:
        doc = results.load(results.location("T0", False, REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        return None
    return next((e for e in entries if isinstance(e, dict) and e.get("gate") == "bench"), None)


def _shown(path: Path) -> str:
    return path.relative_to(REPO).as_posix() if path.is_relative_to(REPO) else str(path)


def bench_cmd(args, r: Run) -> int:
    _host(r)
    aa = not args.b  # A/A without --b; with --b an A/B run, refused below if both arms map the same libraries
    ctx = Ctx(root=REPO)
    cfg, config_sha = bench.read_config(lambda: ctx.text(bench.CONFIG))
    stage = _stage(ctx.budgets(), args.stage)
    protocol = cfg["protocol"] if aa else bench.ab_protocol(cfg["protocol"], stage, args.stage)
    data = r.data
    data.update(mode="A/A" if aa else "A/B", config=bench.CONFIG, config_sha256=config_sha,
                protocol=protocol, stage={"name": args.stage, **stage} if not aa else None,
                host_before=host_conditions())
    if not aa:
        print(f"x bench: A/B under [stages.{args.stage}], status {stage['status']}"
              + ("" if stage["status"] == "frozen" else " (not frozen: the owner has not approved these budgets)"))
    if bench.host_model() != cfg["runner"]["cpu_model"]:
        raise GateError(f"the pinning in {bench.CONFIG} is for {cfg['runner']['cpu_model']}, this host is "
                        f"{bench.host_model() or 'unknown'}")
    a = Path(args.a).resolve() if args.a else REPO / "__release_lnx"
    b = Path(args.b).resolve() if args.b else a
    for tree in {a, b}:
        if not (tree / "daal/latest/lib/intel64/libonedal_core.so").exists():
            raise GateError(f"no release in {tree}; run x build first")
    grid = bench.cells(cfg)
    pend, reason = cfg["pending"]["isas"], cfg["pending"]["reason"]
    skipped = [c["name"] for c in grid if c["isa"] in pend]
    chosen = [c for c in grid if not args.cells or fnmatch.fnmatch(c["name"], args.cells)]
    todo = [c for c in chosen if c["isa"] not in pend]
    if not todo:
        raise GateError(f"no measured cell matches {args.cells}")
    if skipped:
        print(f"x bench: {len(skipped)} of {len(grid)} cells (ISA {', '.join(sorted(pend))}) not measured: {reason}; "
              "they are no part of this gate")
    reported = bench.exempt(cfg, todo, aa, _aa_entry(), config_sha)
    if reported:
        print(f"x bench: {len(reported)} cells measured and reported, not gated: {cfg['reported']['reason']}")
    elif not aa and any(not bench.gated(cfg, c) for c in todo):
        print("x bench: no passing A/A run of this config in dev/gates/results/T0.json, so every cell is gated")
    logs = _logs("bench")
    start = time.monotonic()
    data.update(not_measured={"isas": sorted(pend), "reason": reason, "cells": skipped, "dispatch": [],
                              "not_honored": []},
                reported={**cfg["reported"], "cells": reported}, runs_log=_shown(logs / "runs.jsonl"))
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
    data["mkl_isa"] = bench.mkl_isa_lines(arm_a, cfg)
    # Each cell's own call shows the kernel it runs; a cell that does not run the ISA it asks for is not measured.
    probed = todo + [c for c in chosen if c["isa"] in pend]
    data["kernel_dispatch"] = {arm["tag"]: bench.dispatch_lines(arm, cfg, probed)
                               for arm in ([arm_a] if aa else [arm_a, arm_b])}
    problems, honored = [], {c["name"] for c in todo}
    for tag, lines in data["kernel_dispatch"].items():
        bad, notes = bench.dispatch_problems(lines, set(pend))
        problems += [f"ISA not honored ({tag}), so not measured: {m}" for m in bad]
        data["not_measured"]["not_honored"] += [f"({tag}) {m}" for m in bad]
        data["not_measured"]["dispatch"] += [f"({tag}) {m}" for m in notes]
        honored -= set(bench.dispatch_mismatches(lines))
    for m in data["not_measured"]["dispatch"]:
        print(f"note: not measured: {reason}: {m}")
    todo = [c for c in todo if c["name"] in honored]
    print(f"x bench: {data['mode']}, {len(todo)} cells, {protocol['pairs']} pairs each; runs in {logs / 'runs.jsonl'}")
    rec: dict = {}
    bench.run_pairs(arm_a, arm_b, cfg, todo, logs / "runs.jsonl", protocol, rec)
    summary, cell_problems = bench.summarize(rec, protocol, aa, None if aa else stage["perf_margin_pct"], set(reported))
    problems += cell_problems
    if args.cells:
        problems.append(f"--cells {args.cells}: {len(todo)} of {len(grid) - len(skipped)} measured cells, not the gate")
    for p in problems:
        print(f"FAIL {p}")
    data.update(host_after=host_conditions(), wall_s=round(time.monotonic() - start, 1), cells=summary, problems=problems)
    return 1 if problems else 0
