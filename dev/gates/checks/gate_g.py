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
"""Gate G (T0, ADR 0003): Rust is a go only if T4c's comparison meets the frozen [gate_g]; a tie favors C++.

Inactive until dev/gates/results/T4c.json exists. Its `compare` entry holds, for the Rust arm against
the C++ arm: `margin_pct` and the A/B verdict of each cell (`cells`), whether each arm passes
[stages.S2] (`stage_s2`), the normalized bytes of libonedal_core per arm (`normalized_bytes`), the
defects and lines per arm, and `unsafe_outside_ffi_isa`. Every message is a reason for a no-go.
"""

import json

from xlib.core import BUDGETS
from xlib.stats import number

INPUT = "dev/gates/results/T4c.json"
ARMS = ("rust", "cpp")


def _benefit(metric: str, counts: dict, pct: float) -> tuple[bool, bool]:
    """(Rust better, Rust worse) by at least pct of the C++ count and at least 3."""
    rust, cpp = counts["rust"], counts["cpp"]
    return cpp - rust >= max(3, cpp * pct / 100), rust - cpp >= max(3, cpp * pct / 100)


def run(ctx):
    if not ctx.exists(INPUT):
        return []
    g = ctx.budgets().get("gate_g", {})
    out = []
    if g.get("frozen") is not True:
        out.append(f"no-go: {BUDGETS} [gate_g] is {g.get('status', 'unset')!r}, not frozen: no approved thresholds")
    keys = ("min_benefit_pct", "max_perf_cost_pct", "max_size_cost_pct")
    if not all(number(g.get(k)) for k in keys):
        return out + [f"no-go: [gate_g] {', '.join(k for k in keys if not number(g.get(k)))} not finite numbers"]
    try:
        doc = json.loads(ctx.text(INPUT))
        data = next(e["data"] for e in doc["entries"] if e.get("gate") == "compare")
        cells, s2, size = data["cells"], data["stage_s2"], data["normalized_bytes"]
        defects, lines, unsafe = data["defects"], data["lines"], data["unsafe_outside_ffi_isa"]
    except (json.JSONDecodeError, KeyError, StopIteration, TypeError) as e:
        return out + [f"no-go: {INPUT} has no complete `compare` entry ({type(e).__name__}: {e})"]
    if data.get("margin_pct") != g["max_perf_cost_pct"]:
        out.append(f"no-go: cells judged at margin {data.get('margin_pct')}, [gate_g] max_perf_cost_pct is "
                   f"{g['max_perf_cost_pct']}")
    if not cells:
        out.append("no-go: no benchmark cell")
    out += [f"no-go: performance cost in {c} ({v}; an inconclusive cell counts)" for c, v in sorted(cells.items())
            if v != "pass"]
    out += [f"no-go: the {arm} arm does not pass [stages.S2] against the legacy kernel" for arm in ARMS
            if s2.get(arm) is not True]
    if sorted(size.get("rust", {})) != sorted(size.get("cpp", {})) or not size.get("cpp"):
        out.append("no-go: the arms report different libraries for their size")
    for lib in sorted(set(size.get("rust", {})) & set(size.get("cpp", {}))):
        r, c = size["rust"][lib], size["cpp"][lib]
        if r > c * (1 + g["max_size_cost_pct"] / 100):
            out.append(f"no-go: size cost in {lib}: {r} bytes against {c}, above +{g['max_size_cost_pct']}%")
    verdicts = {m: _benefit(m, counts, g["min_benefit_pct"]) for m, counts in (("defects", defects), ("lines", lines))}
    if not any(better for better, _ in verdicts.values()):
        out.append(f"no-go: Rust is not better by {g['min_benefit_pct']}% and 3 in defects or lines "
                   "(a tie favors C++)")
    out += [f"no-go: Rust is worse in {m} by {g['min_benefit_pct']}% and 3" for m, (_, worse) in verdicts.items()
            if worse]
    if unsafe != 0:
        out.append(f"no-go: {unsafe} unsafe lines outside rust/ffi and rust/isa")
    return out
