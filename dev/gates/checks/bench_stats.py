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
"""Bench rules (T0): x bench's per-cell decision on paired runs (plan B3); fixtures replay recorded pairs.

A/A: the median interval of d = ln(t_B / t_A) at the confidence lies within +-precision_pct. A/B: the
cell passes if the interval's high end is at most +margin, fails if its low end is above it, and is
inconclusive otherwise, which is not a pass. Too few pairs for the confidence, a run on the wrong
number of threads or not mapping exactly the oneDAL library files of its arm, or a margin that is
not a finite number fail (xlib/stats.py). The grid in dev/gates/bench/covariance.toml names pinning
and an MKL ISA for every cell, each pending ISA (not measured) is an ISA of the grid with a reason,
warmup_s is a finite number >= 0, and pairs_by_threads raises the A/A pairs of a thread count of the
grid (an A/B run takes the stage's perf_repetitions in every cell); a request for a gated ISA is
honored only if the probe saw that kernel instantiation run (a pending ISA's probe is a note); a
driver whose output is not one complete JSON line fails the run, and distinct A and B must map
oneDAL libraries of different content (xlib/bench.py).
"""

import tomllib
from pathlib import Path

from xlib import bench, stats
from xlib.core import GateError

# Inputs are measured pairs, which only x bench has; a fixture case records them in inputs.toml.
TREE_CHECK = False
RUNS_IN = "x bench, on the T0 host"


def _probe_problems(probe: dict) -> list[str]:
    """bench.dispatch_lines on probe["config"], each driver process replaced by the recorded exit code and
    output of its ISA (probe["runs"]), then the problems bench.dispatch_problems finds."""
    def process(cmd, **_):
        r = probe["runs"][cmd[cmd.index("--isa") + 1]]
        return r["code"], r["out"]
    arm = {"tag": "a", "driver": Path("/fixture/covariance_bench"), "libdir": Path("/fixture/lib")}
    real, bench.capture = bench.capture, process
    try:
        return bench.dispatch_problems(bench.dispatch_lines(arm, probe["config"]), bench.pending(probe["config"])[0])[0]
    except GateError as e:
        return [f"x bench stops: {e}"]
    finally:
        bench.capture = real


def run(ctx):
    if not ctx.fixture:
        return []
    inputs = tomllib.loads((ctx.case / "inputs.toml").read_text(encoding="utf-8"))
    p = inputs["protocol"]
    out = []
    for c in inputs.get("aa", []):
        out += stats.aa_problems(c["name"], c["d"], p["confidence"], p["precision_pct"])
    for c in inputs.get("ab", []):
        out += stats.ab_problems(c["name"], c["d"], p["confidence"], c["margin_pct"])
    for c in inputs.get("run", []):
        out += stats.run_problems(c["name"], c["run"], c["threads"], c["files"])
    for c in inputs.get("calibrate", []):
        got = stats.calibrate_iters(c["t_iter"], c.get("measure_s", p["measure_s"]), p["min_iters"], p["max_iters"])
        if got != c["iters"]:
            out.append(f"calibrate {c['t_iter']} s: {got} timed calls, recorded {c['iters']}")
    if "config" in inputs:
        out += bench.config_problems(inputs["config"])
    for c in inputs.get("cell_pairs", []):
        protocol = bench.ab_protocol(c["protocol"], c["stage"]) if "stage" in c else c["protocol"]
        got = bench.cell_pairs(protocol, {"threads": c["threads"]})
        if got != c["pairs"]:
            out.append(f"cell_pairs at {c['threads']} threads: {got}, recorded {c['pairs']}")
    out += bench.dispatch_problems(inputs.get("dispatch", {}), set())[0]
    if "probe" in inputs:
        out += _probe_problems(inputs["probe"])
    for c in inputs.get("parse", []):
        try:
            bench.parse_run(c["name"], c["code"], c["out"])
        except GateError as e:
            out.append(str(e))
    for c in inputs.get("arms", []):
        m = bench.arms_problem(Path(c["a"]), Path(c["b"]), c["sums_a"], c["sums_b"])
        out += [m] if m else []
    return out
