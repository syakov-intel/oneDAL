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
"""Gate G (T0, ADR 0012): Rust is a go only if T4c's comparison meets the frozen [gate_g]; a tie favors C++.

Inactive until dev/gates/results/T4c.json exists. Its `compare` entry holds, for the Rust arm against
the C++ arm: `margin_pct`, `config_sha256` and the A/B verdict of every cell of the grid in
dev/gates/bench/covariance.toml (`cells`), whether each arm passes [stages.S2] (`stage_s2`), the
normalized bytes of `libonedal_core.so` and `libonedal_core.a` per arm (`normalized_bytes`), the
defects and lines per arm, and `unsafe_outside_ffi_isa`. The A/A entry `bench` of
dev/gates/results/T0.json must have passed for that grid at a precision of at most half the margin,
with every cell of the grid measured and within it (pending cells count against a go).
Every message is a reason for a no-go.
"""

import json

from xlib.bench import CONFIG, cells as grid_cells
from xlib.core import BUDGETS, sha256_text
from xlib.stats import number

INPUT = "dev/gates/results/T4c.json"
AA = "dev/gates/results/T0.json"
ARMS = ("rust", "cpp")
LIBS = ("libonedal_core.so", "libonedal_core.a")


def _benefit(metric: str, counts: dict, pct: float) -> tuple[bool, bool]:
    """(Rust better, Rust worse) by at least pct of the C++ count and at least 3."""
    rust, cpp = counts["rust"], counts["cpp"]
    return cpp - rust >= max(3, cpp * pct / 100), rust - cpp >= max(3, cpp * pct / 100)


def _aa_entry(ctx) -> dict | None:
    try:
        doc = json.loads(ctx.text(AA)) if ctx.exists(AA) else {}
    except json.JSONDecodeError:
        return None
    return next((e for e in doc.get("entries", []) if isinstance(e, dict) and e.get("gate") == "bench"), None)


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
    grid = {c["name"] for c in grid_cells(ctx.toml(CONFIG))} if ctx.exists(CONFIG) else set()
    if not grid or set(cells) != grid:
        out.append(f"no-go: the cells are not the grid of {CONFIG} ({len(grid - set(cells))} missing, "
                   f"{len(set(cells) - grid)} unknown)")
    out += [f"no-go: performance cost in {c} ({v}; an inconclusive cell counts)" for c, v in sorted(cells.items())
            if v != "pass"]
    config_sha = sha256_text(ctx.text(CONFIG)) if ctx.exists(CONFIG) else None
    if data.get("config_sha256") != config_sha:
        out.append(f"no-go: the cells were measured with another {CONFIG} (sha256 {data.get('config_sha256')})")
    aa = _aa_entry(ctx) or {}
    precision = aa.get("data", {}).get("protocol", {}).get("precision_pct")
    if aa.get("exit_code") != 0 or aa.get("data", {}).get("config_sha256") != config_sha:
        out.append(f"no-go: no passing A/A run of this grid in {AA} (gate `bench`)")
    elif not (number(precision) and 0 < precision and 2 * precision <= g["max_perf_cost_pct"]):
        out.append(f"no-go: the A/A precision +-{precision}% cannot resolve a margin of {g['max_perf_cost_pct']}% "
                   "(it must be at most half of it)")
    else:
        held = {c.get("cell") for c in aa["data"].get("cells") or [] if isinstance(c, dict) and c.get("ok") is True}
        if grid - held:
            out.append(f"no-go: the A/A run reached its precision in {len(grid & held)} of {len(grid)} cells of the "
                       f"grid; {len(grid - held)} not measured or imprecise")
    out += [f"no-go: the {arm} arm does not pass [stages.S2] against the legacy kernel" for arm in ARMS
            if s2.get(arm) is not True]
    for lib in LIBS:
        r, c = size.get("rust", {}).get(lib), size.get("cpp", {}).get(lib)
        if not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in (r, c)):
            out.append(f"no-go: no size of {lib} for both arms")
        elif r > c * (1 + g["max_size_cost_pct"] / 100):
            out.append(f"no-go: size cost in {lib}: {r} bytes against {c}, above +{g['max_size_cost_pct']}%")
    if not all(isinstance(c.get(a), int) and not isinstance(c.get(a), bool) and c.get(a) >= 0
               for c in (defects, lines) for a in ARMS):
        return out + ["no-go: defects and lines must be non-negative integers for both arms"]
    verdicts = {m: _benefit(m, counts, g["min_benefit_pct"]) for m, counts in (("defects", defects), ("lines", lines))}
    if not any(better for better, _ in verdicts.values()):
        out.append(f"no-go: Rust is not better by {g['min_benefit_pct']}% and 3 in defects or lines "
                   "(a tie favors C++)")
    out += [f"no-go: Rust is worse in {m} by {g['min_benefit_pct']}% and 3" for m, (_, worse) in verdicts.items()
            if worse]
    if unsafe != 0:
        out.append(f"no-go: {unsafe} unsafe lines outside rust/ffi and rust/isa")
    return out
