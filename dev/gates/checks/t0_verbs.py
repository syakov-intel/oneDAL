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
(.ci/scripts/test.sh output); x test and x bench refuse a release x build did not make from this
commit and tree state, or whose libraries changed since; the GNU time record gives wall time and peak RSS
and `nm` the defined global symbols of an archive (xlib/t0.py, measure.py, artifacts.py).
"""

import tomllib

from xlib import artifacts, measure, t0

# Inputs are a host and tool output, which only the verbs see; a fixture case records them in inputs.toml.
TREE_CHECK = False
RUNS_IN = "x build, x test and x bench, on the T0 host"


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
        out += [f"release {name}: {m}" for m in t0.release_problems(r.get("stamp"), r["state"], r["digests"],
                                                                   r.get("outputs", []))]
    for name, u in sorted(inputs.get("sources", {}).items()):
        got = t0.untracked_sources(u["untracked"], u["outputs"])
        if got != u["counted"]:
            out.append(f"sources {name}: counts {got}, recorded {u['counted']}")
    for name, f in sorted(inputs.get("file_state", {}).items()):
        got = [t0.file_state(**e) for e in f["entries"]]
        if len(set(got)) != len(got):
            out.append(f"file_state {name}: entries that differ collect alike: {got}")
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
