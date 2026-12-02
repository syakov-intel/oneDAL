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
"""T0 verbs (T0): how x build, x test and x bench decide and record; fixtures replay hosts and tool output.

One rule records every run (t0.run): the gate's entry becomes `started` (exit 1) first, then the
outcome of a verb that returns, `failed` for one that raises (a refusal, a crash, an interrupt), and
stays `started` for one that is killed; --scratch writes __work_t0/scratch/<tracer>.json instead, so the
gate's own entry stays. The verbs refuse a host that misses a T0 preflight row; a Bazel test step
fails on a nonzero exit, no test or a test not PASSED (from --build_event_json_file); a package smoke
test fails on a nonzero exit, a missing static or dynamic run, no passed example, a FAILED example or
a failed CMake step (.ci/scripts/test.sh output); x build --record-baseline writes no baseline from a
tree that differs from HEAD or changes during a build, from builds of two commits, or when the other
flag value's release changed meanwhile; x test and x bench refuse a release x build did not
make at this commit from a clean tree (`git status`: no change to a tracked file, no untracked file;
ignored files and the gates' results and baselines do not count), a tree that is not clean now, or
libraries whose content changed since; the GNU time record gives wall time and peak RSS and `nm` the
defined global symbols of an archive (xlib/t0.py, results.py, measure.py, artifacts.py).
"""

import argparse
import contextlib
import errno
import io
import json
import signal
import subprocess
import sys
import tomllib
from pathlib import Path

from xlib import artifacts, cli, measure, results, t0
from xlib.core import GATES, GateError

# Inputs are a host and tool output, which only the verbs see; a fixture case records them in inputs.toml.
TREE_CHECK = False
RUNS_IN = "x build, x test and x bench, on the T0 host"

OUTCOMES = {
    "return 0": lambda args, r: 0,
    "return 1": lambda args, r: 1,
    "refused": lambda args, r: (_ for _ in ()).throw(GateError("refused by the fixture")),
    "crash": lambda args, r: (_ for _ in ()).throw(RuntimeError("crash in the fixture")),
    "interrupt": lambda args, r: (_ for _ in ()).throw(KeyboardInterrupt()),
}
VERBS = {"build": "build", "test": "test", "bench": "bench_cmd"}
# A child process for the outcomes no handler of the parent may see: a kill (the verb exits at once, as
# a killed one stops) or SIGTERM (which t0.run turns into a failure, exit 1).
CHILD = """import os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from xlib import cli, t0
t0.REPO = Path(sys.argv[2])
stop = {"killed": lambda args, r: os._exit(9), "terminated": lambda args, r: signal.raise_signal(signal.SIGTERM)}
setattr(t0, sys.argv[3], stop[sys.argv[4]])
sys.exit(cli.main(sys.argv[5:]))
"""


def _rule(name: str, case: dict, repo: Path) -> list[str]:
    """Run `x <argv>` through cli.main in the case's repository, its verb replaced by the outcome (or the
    real verb on a host failing the preflight), on results files seeded with a passed entry of the gate
    (`seed`: a file that is not JSON, or one with NaN or 1e400 in another gate's entry). Then x must exit 0
    for passed, 1 otherwise (9 for a kill); the entry written must have status `status` and, with
    `error`, an error naming it; the gate's entry in the other file must be as seeded."""
    argv, scratch = case["argv"], "--scratch" in case["argv"]
    verb, gate, out = argv[0], case["gate"], case["outcome"]
    seeded = {"name": results.CURRENT, "entries": [{"gate": gate, "status": "passed", "exit_code": 0, "seeded": True}]}
    for s in (False, True):
        path = results.location(results.CURRENT, s, repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(seeded)
        if s == scratch and case.get("seed"):
            text = {"corrupt": "{not json", "nan": text[:-2] + ', {"gate": "other", "value": NaN}]}',
                    "huge": text[:-2] + ', {"gate": "other", "value": 1e400}]}'}[case["seed"]]
        path.write_text(text, encoding="utf-8")
    if out in ("killed", "terminated"):
        rc = subprocess.run([sys.executable, "-c", CHILD, str(GATES), str(repo), VERBS[verb], out, *argv],
                            capture_output=True, check=False, timeout=120).returncode
    else:
        real = t0.REPO, getattr(t0, VERBS[verb]), t0.preflight.probe, results.record
        t0.REPO = repo
        if out == "host refused":
            t0.preflight.probe = lambda: {"os": "Windows", "arch": "AMD64", "python": "3.12.3"}
        elif out == "interrupt at start":
            # Ctrl-C while the started entry is written, before any verb runs.
            def record(*a, **k):
                if a[2] == "started":
                    signal.raise_signal(signal.SIGINT)
                return real[3](*a, **k)
            results.record = record
        else:
            setattr(t0, VERBS[verb], OUTCOMES[out])
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main(argv)
        except Exception:  # noqa: BLE001  the interpreter exits 1 on an uncaught exception
            rc = 1
        except BaseException as e:  # noqa: BLE001  an interrupt escaping cli.main would exit 130
            rc = f"{type(e).__name__} raised"
        finally:
            t0.REPO, t0.preflight.probe, results.record = real[0], real[2], real[3]
            setattr(t0, VERBS[verb], real[1])
    want_rc = 9 if out == "killed" else 0 if case["status"] == "passed" else 1
    problems = [] if rc == want_rc else [f"rule {name}: x {verb} exited {rc}, not {want_rc}"]
    for s in (scratch, not scratch):
        entry = next((e for e in json.loads(results.location(results.CURRENT, s, repo).read_text(encoding="utf-8"))["entries"]
                      if e.get("gate") == gate), {})
        got = "seeded" if entry.get("seeded") else f"{entry.get('status')}, exit {entry.get('exit_code')}"
        want = (f"{case['status']}, exit {0 if case['status'] == 'passed' else 1}" if s == scratch else "seeded")
        if got != want:
            problems.append(f"rule {name}: {'scratch' if s else 'results'} entry {gate} is {got}, not {want}")
        error = str(entry.get("data", {}).get("error", ""))
        if s == scratch and case.get("error") and case["error"] not in error:
            problems.append(f"rule {name}: the error is {error!r}, not one naming {case['error']!r}")
    return problems


# A child that writes an entry of gate `child` to the results file of the repository given.
WRITER = """import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from xlib import results
print("ready", flush=True)
results.record("T0", "child", "passed", {"python": "fixture"}, {}, False, Path(sys.argv[2]))
"""


def _lock(repo: Path) -> list[str]:
    """While this process holds the results file's lock, a child's write waits, and it reads the file
    only then: an entry this process writes meanwhile is still there, beside the child's, once released."""
    path = results.location("T0", False, repo)
    with results.locked(path):
        child = subprocess.Popen([sys.executable, "-c", WRITER, str(GATES), str(repo)], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
        child.stdout.readline()  # imported; its write takes well under the 5 s it is given
        try:
            child.wait(timeout=5)
            waited = False
        except subprocess.TimeoutExpired:
            waited = True
        path.write_text(json.dumps({"name": "T0", "entries": [{"gate": "parent"}]}), encoding="utf-8")
    err = child.communicate(timeout=60)[1].decode("utf-8", "replace")
    gates = {e.get("gate") for e in results.load(path.read_text(encoding="utf-8"))["entries"]} if path.is_file() else set()
    out = [] if waited else ["lock: a child wrote the results file while the lock was held"]
    return out + [f"lock: the {g} entry is missing ({err[-200:]})" for g in ("parent", "child") if g not in gates]


def _acquire(case: dict) -> list[str]:
    """results.acquire on a lock that raises the case's errors in turn (busy: another writer holds it;
    denied: any other error), then holds; it must fail exactly when the case says."""
    errors = list(case["errors"])

    def lock():
        if errors:
            e = errors.pop(0)
            raise OSError(errno.EDEADLOCK if e == "busy" else errno.EACCES, e)
    try:
        results.acquire(lock, "fixture")
        failed = False
    except GateError:
        failed = True
    return [] if failed == case["fails"] else [f"acquire {case['errors']}: failed is {failed}, not {case['fails']}"]


def _baseline_guard(case: dict, repo: Path) -> list[str]:
    """x build --record-baseline in the case's repository with every tool replaced, the other flag value's
    release tree changing during the builds (`changed`) or not: it must exit 1 and write no baseline when
    it changed, exit 0 and write it otherwise; `written` is the expectation the case records."""
    written: list[bool] = []
    tree = {"links": {}, "shared": {}, "static": {}}
    snapshots = iter([{"lib/libx.so": "aa"}, {"lib/libx.so": "bb" if case["changed"] else "aa"}])
    names = ("REPO", "_host", "timed", "capture", "host_conditions", "_abi_checks", "_write_baseline")
    saved, saved_describe, saved_digests = {n: getattr(t0, n) for n in names}, artifacts.describe, t0.t1.tree_digests
    patch = {"REPO": repo, "_host": lambda r: {}, "capture": lambda *a, **k: (0, ""), "host_conditions": lambda: {},
             "timed": lambda name, cmd, cwd, log, env=None, roots=(): measure.Step(name, cmd, str(cwd), 0, 1.0, None,
                                                                                   None, str(log)),
             "_abi_checks": lambda *a, **k: [], "_write_baseline": lambda *a, **k: written.append(True)}
    for n, v in patch.items():
        setattr(t0, n, v)
    artifacts.describe, t0.t1.tree_digests = (lambda libdir: (tree, {}, {})), (lambda root: next(snapshots))
    try:
        args = argparse.Namespace(verb="build", repeat=1, rust=False, record_baseline=True, scratch=True)
        with contextlib.redirect_stdout(io.StringIO()):
            code = t0.build(args, t0.Run({"python": "fixture"}))
    finally:
        for n, v in saved.items():
            setattr(t0, n, v)
        artifacts.describe, t0.t1.tree_digests = saved_describe, saved_digests
    got = (code, bool(written))
    want = (0 if case["written"] else 1, case["written"])
    return [] if got == want else [f"baseline guard changed={case['changed']}: exit {got[0]}, written {got[1]}, "
                                   f"not exit {want[0]}, written {want[1]}"]


def run(ctx):
    if not ctx.fixture:
        return []
    inputs = tomllib.loads((ctx.case / "inputs.toml").read_text(encoding="utf-8"))
    out = []
    if "host" in inputs:
        out += [f"refused: {m}" for m in t0.refusal(inputs["host"])]
    for name, b in sorted(inputs.get("bazel", {}).items()):
        out += t0.bep_problems(name, b["exit_code"], t0.bep_summary(b["bep"]))
    for name, s in sorted(inputs.get("smoke", {}).items()):
        out += t0.smoke_problems(name, s["exit_code"], t0.smoke_summary(s["log"]))
    for name, r in sorted(inputs.get("release", {}).items()):
        # Without a recorded state, the case's git/ and work/ files are the tree; stamp sha "HEAD" is its commit.
        state = r["state"] if "state" in r else t0.tree_state(ctx.repo)
        stamp = r.get("stamp")
        if stamp and stamp.get("sha") == "HEAD":
            stamp = {**stamp, "sha": ctx.repo_head}
        out += [f"release {name}: {m}" for m in t0.release_problems(stamp, state, r["digests"], r.get("rust", False))]
    if "baseline_tree" in inputs:
        out += t0.baseline_tree_problems(inputs["baseline_tree"])
    for name, case in sorted(inputs.get("rule", {}).items()):
        out += _rule(name, case, ctx.repo)
    if inputs.get("lock"):
        out += _lock(ctx.repo)
    for case in inputs.get("acquire", []):
        out += _acquire(case)
    for case in inputs.get("baseline_guard", []):
        out += _baseline_guard(case, ctx.repo)
    for name, n in sorted(inputs.get("nm", {}).items()):
        got = artifacts.parse_nm_archive(n["text"])
        if got != n["symbols"]:
            out.append(f"nm {name}: parsed {got}, recorded {n['symbols']}")
    for name, g in sorted(inputs.get("gnu_time", {}).items()):
        got = measure.parse_gnu_time(g["text"])
        want = {k: g.get(k) for k in ("exit_code", "wall_s", "max_rss_kib")}
        if got != want:
            out.append(f"gnu_time {name}: parsed {got}, recorded {want}")
    return out
