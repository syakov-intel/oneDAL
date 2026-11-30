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
"""T0 verbs (T0): how x build, x test and x bench decide; fixtures replay recorded hosts and tool output.

They refuse a host that misses a T0 preflight row; a Bazel test step fails on a nonzero exit, no test
or a test not PASSED (from --build_event_json_file); a package smoke test fails on a nonzero exit, a
missing static or dynamic run, no passed example, a FAILED example or a failed CMake step
(.ci/scripts/test.sh output); x test and x bench refuse a release x build did not make at this
commit from a clean tree (`git status`: no change to a tracked file, no untracked file; ignored files
and the gates' results and baselines do not count), a tree that is not clean now, or libraries whose
content changed since; the GNU time record gives wall time and peak RSS and `nm` the defined global
symbols of an archive (xlib/t0.py, measure.py, artifacts.py).
"""

import argparse
import json
import tempfile
import tomllib
from pathlib import Path

from xlib import artifacts, measure, t0

# Inputs are a host and tool output, which only the verbs see; a fixture case records them in inputs.toml.
TREE_CHECK = False
RUNS_IN = "x build, x test and x bench, on the T0 host"


def _early_stop(name: str, case: dict) -> list[str]:
    """Run x test or x bench with the host check stubbed on a results file whose entry of `seeded` passed;
    the verb stops before its work (x test: --logs is a file; x bench: --b is no release), and the
    entry of `gate` must then be exit 1. x build is left out: its next step deletes the release."""
    with tempfile.TemporaryDirectory(prefix="x-early-stop-") as tmp:
        res, logs = Path(tmp) / "T0.json", Path(tmp) / "logs-is-a-file"
        logs.write_text("", encoding="utf-8")
        res.write_text(json.dumps({"name": "T0", "entries": [
            {"gate": case["seeded"], "sha": "0" * 40, "dirty": False, "toolchain": {"python": "x"}, "exit_code": 0}]}),
            encoding="utf-8")
        args = argparse.Namespace(results=str(res), logs=str(logs) if case["verb"] == "test" else None, a=None,
                                  b=str(Path(tmp) / "no-release") if case["verb"] == "bench" else None,
                                  stage="S2", cells=None)
        real = t0._host, t0._toolchain
        t0._host, t0._toolchain = (lambda: {}), (lambda host: {"python": "fixture"})
        try:
            {"test": t0.test, "bench": t0.bench_cmd}[case["verb"]](args)
            stopped = False
        except Exception:  # noqa: BLE001
            stopped = True
        finally:
            t0._host, t0._toolchain = real
        entries = {e["gate"]: e for e in json.loads(res.read_text(encoding="utf-8"))["entries"]}
    out = [] if stopped else [f"early_stop {name}: x {case['verb']} did not stop"]
    code = entries.get(case["gate"], {}).get("exit_code")
    return out + ([] if code == 1 else [f"early_stop {name}: entry {case['gate']} is exit {code} after x {case['verb']} stopped"])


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
        out += [f"release {name}: {m}" for m in t0.release_problems(stamp, state, r["digests"])]
    for name, case in sorted(inputs.get("early_stop", {}).items()):
        out += _early_stop(name, case)
    for name, o in sorted(inputs.get("outputs", {}).items()):
        # @REPO@ stands for the work tree the verbs run in.
        args = argparse.Namespace(**{k: o[k].replace("@REPO@", str(t0.REPO)) if o.get(k) else None
                                     for k in ("results", "logs")})
        m = t0._outputs_problem(args)
        out += [f"outputs {name}: {m}"] if m else []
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
