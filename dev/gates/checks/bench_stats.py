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
inconclusive otherwise, which is not a pass; an A/B run takes the stage's perf_repetitions, confidence
and margin, refused unless they are a positive integer, a number in (0, 1) and a finite number >= 0.
Too few pairs for the confidence, a run on the wrong number of threads or not mapping exactly the
oneDAL library files of its arm fail (xlib/stats.py); a cell of a [reported] class keeps its A/A or
A/B verdict out of the gate, not its run problems, and in an A/B run only after an A/A run passed
with the same config (bench.exempt). A cell's request is honored only if the probe of its own call
saw that kernel instantiation run, else it is not measured (a pending ISA's probe is a note); a driver whose output
is not one complete JSON line fails the run, and distinct A and B must map oneDAL libraries of
different content (xlib/bench.py). The host conditions read a /proc status and cgroup file whatever bytes a
thread name or a cgroup path holds (xlib/measure.py). The config's schema: check bench_config.
"""

import math
import tempfile
import tomllib
from pathlib import Path

from xlib import bench, measure, stats
from xlib.core import GateError

# Inputs are measured pairs, which only x bench has; a fixture case records them in inputs.toml.
TREE_CHECK = False
RUNS_IN = "x bench, on the T0 host"


def _probe_problems(probe: dict) -> list[str]:
    """bench.dispatch_lines on every cell of probe["config"], each driver process replaced by the recorded
    exit code and output of its call (probe["runs"]: `<isa>.<rows>x<cols>.<options>`, else `<isa>`), then
    the problems bench.dispatch_problems finds."""
    def process(cmd, **_):
        arg = {k: cmd[cmd.index(f"--{k}") + 1] for k in ("isa", "rows", "cols", "options")}
        call = f"{arg['isa']}.{arg['rows']}x{arg['cols']}.{arg['options']}"
        r = probe["runs"].get(call, probe["runs"].get(arg["isa"]))
        return r["code"], r["out"]
    arm = {"tag": "a", "driver": Path("/fixture/covariance_bench"), "libdir": Path("/fixture/lib")}
    real, bench.capture = bench.capture, process
    try:
        cfg = probe["config"]
        return bench.dispatch_problems(bench.dispatch_lines(arm, cfg, bench.cells(cfg)), bench.pending(cfg)[0])[0]
    except GateError as e:
        return [f"x bench stops: {e}"]
    finally:
        bench.capture = real


def _summarize_problems(cells: list, protocol: dict) -> list[str]:
    """bench.summarize of an A/A run whose pair i has A = 0.5 + i / 100 s and B = A exp(d) s (distinct
    times, so order and values are checked); its gate problems, any cell
    whose `gated` flag is not the inverse of `reported`, and any summary whose d is not the unrounded
    ln(B / A) of its pairs or whose A_s and B_s are not their times (gate_g decides on them)."""
    rec = {c["name"]: {"iters": 1, "warmup": 1, "calibration_s": 1.0, "problems": list(c.get("run_problems", [])),
                       "pairs": [{"A_s": 0.5 + i / 100, "B_s": (0.5 + i / 100) * math.exp(x), "first": "A",
                                  "A_checksum": "c", "B_checksum": "c", "A_maxrss_kib": 1, "B_maxrss_kib": 1}
                                 for i, x in enumerate(c["d"])]} for c in cells}
    reported = {c["name"] for c in cells if c["reported"]}
    summary, problems = bench.summarize(rec, protocol, True, None, reported)
    exact = {n: [math.log(q["B_s"] / q["A_s"]) for q in r["pairs"]] for n, r in rec.items()}
    return (problems + [f"summarize {s['cell']}: gated is {s['gated']}" for s in summary if s["gated"] == (s["cell"] in reported)]
            + [f"summarize {s['cell']}: d is not the unrounded ln(B / A) of its pairs" for s in summary
               if s["d"] != exact[s["cell"]]]
            + [f"summarize {s['cell']}: A_s and B_s are not the times of its pairs" for s in summary
               if [s["A_s"], s["B_s"]] != [[q[k] for q in rec[s["cell"]]["pairs"]] for k in ("A_s", "B_s")]])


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
    for c in inputs.get("ab_protocol", []):
        try:
            got = bench.ab_protocol(p, c["stage"], "S2")["pairs"]
        except GateError as e:
            out.append(str(e))
            continue
        if got != c["pairs"]:
            out.append(f"ab_protocol: {got} pairs, recorded {c['pairs']}")
    out += _summarize_problems(inputs.get("summarize", []), p)
    for c in inputs.get("exempt", []):
        cfg = {"reported": {"class": c["classes"]}}
        got = bench.exempt(cfg, c["cells"], c["aa"], c.get("aa_entry"), c["config_sha256"])
        if got != c["reported"]:
            out.append(f"exempt {c['name']}: reported {got}, recorded {c['reported']}")
    out += bench.dispatch_problems(inputs.get("dispatch", {}), set())[0]
    if "probe" in inputs:
        out += _probe_problems(inputs["probe"])
    for c in inputs.get("parse", []):
        try:
            bench.parse_run(c["name"], c["code"], c["out"])
        except GateError as e:
            out.append(str(e))
    for c in inputs.get("proc", []):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "status").write_bytes(bytes.fromhex(c["status_hex"]))
            (Path(d) / "cgroup").write_bytes(bytes.fromhex(c["cgroup_hex"]) if "cgroup_hex" in c else c["cgroup"].encode())
            got = [measure.cpu_list(measure._allowed(Path(d))), measure._cgroup(d).encode("utf-8", "surrogateescape").hex()]
        want = [c["cpus"], c["group_hex"] if "group_hex" in c else c["group"].encode().hex()]
        if got != want:
            out.append(f"proc {c['name']}: read {got}, recorded {want} (cgroup paths as hex bytes)")
    for c in inputs.get("arms", []):
        m = bench.arms_problem(Path(c["a"]), Path(c["b"]), c["sums_a"], c["sums_b"])
        out += [m] if m else []
    return out
