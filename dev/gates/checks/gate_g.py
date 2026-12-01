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
"""Gate G (T0, ADR 0013): Rust is a go only if T4c's comparison meets the frozen [gate_g] in the gated cells; a tie favors C++.

Inactive until dev/gates/results/T4c.json exists. Its `compare` entry holds, for the Rust arm against
the C++ arm: `margin_pct`, `config_sha256`, per measured cell of the grid in dev/gates/bench/covariance.toml
(`cells`) the A/B `verdict` with `median_pct` and `interval_pct`, whether each arm passes [stages.S2]
(`stage_s2`), the normalized bytes of `libonedal_core.so` and `libonedal_core.a` per arm
(`normalized_bytes`), the defects and lines per arm, and `unsafe_outside_ffi_isa`. The A/A entry `bench`
of dev/gates/results/T0.json must have passed with that config at a precision of at most half the
margin, every gated cell within it; a gated cell is a pass only if its interval gives one at the margin.
Only gated cells decide: notes() shows the cells of [reported] classes with their numbers and lists the
cells of [pending] ISAs; neither blocks a go.
Every message is a reason for a no-go.
"""

import json

from xlib import bench
from xlib.core import BUDGETS, GateError, sha256_text
from xlib.stats import number

INPUT = "dev/gates/results/T4c.json"
AA = "dev/gates/results/T0.json"
CONFIG = bench.CONFIG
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


def _classes(ctx) -> tuple[dict, str, str] | str:
    """({"gated", "reported", "pending"} -> cell names in grid order, config sha256, why the pending ISAs
    are not measured), or why there are no classes."""
    if not ctx.exists(CONFIG):
        return f"{CONFIG} is missing"
    try:
        cfg, sha = bench.read_config(lambda: ctx.text(CONFIG))
    except GateError as e:
        return f"{CONFIG} is not a valid bench config ({e})"
    pend, reason = bench.pending(cfg)
    out = {"gated": [], "reported": [], "pending": []}
    for c in bench.cells(cfg):
        out["pending" if c["isa"] in pend else "gated" if bench.gated(cfg, c) else "reported"].append(c["name"])
    return out, sha, reason


def _compare(ctx) -> dict:
    """The `compare` entry's data; KeyError, StopIteration, TypeError or JSONDecodeError if there is none."""
    doc = json.loads(ctx.text(INPUT))
    return next(e["data"] for e in doc["entries"] if e.get("gate") == "compare")


def _verdict(v) -> str:
    return str(v.get("verdict", "no verdict")) if isinstance(v, dict) else "no verdict"


def _interval(v) -> tuple[float, float] | None:
    ci = v.get("interval_pct") if isinstance(v, dict) else None
    ok = isinstance(ci, list) and len(ci) == 2 and all(number(x) for x in ci) and ci[0] <= ci[1]
    return (ci[0], ci[1]) if ok else None


def _from_interval(ci: tuple[float, float], margin) -> str:
    """The verdict stats.ab_verdict gives an interval at margin, both in percent (exp(x) - 1 is monotonic)."""
    return "pass" if ci[1] <= margin else "fail" if ci[0] > margin else "inconclusive"


def _cost(name: str, v, margin) -> str | None:
    """Why a gated cell's record is a cost: its verdict is not a pass, or its interval does not back one."""
    verdict, ci = _verdict(v), _interval(v)
    if verdict != "pass":
        return f"no-go: performance cost in gated cell {name} ({verdict}; an inconclusive gated cell counts)"
    if ci is None:
        return f"no-go: performance cost in gated cell {name} (a pass without an interval)"
    if _from_interval(ci, margin) != "pass":
        return (f"no-go: performance cost in gated cell {name} (a pass, but its interval [{ci[0]:+.2f}%, {ci[1]:+.2f}%] "
                f"gives {_from_interval(ci, margin)} at the margin +{margin}%)")
    return None


def _numbers(v) -> str:
    m = v.get("median_pct") if isinstance(v, dict) else None
    ci = _interval(v)
    return (f"median {m:+.2f}%" if number(m) else "no median") + (
        f", interval [{ci[0]:+.2f}%, {ci[1]:+.2f}%]" if ci else ", no interval")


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
        data = _compare(ctx)
        cells, s2, size = data["cells"], data["stage_s2"], data["normalized_bytes"]
        defects, lines, unsafe = data["defects"], data["lines"], data["unsafe_outside_ffi_isa"]
        if not isinstance(cells, dict):
            raise TypeError("cells is not an object")
    except (json.JSONDecodeError, KeyError, StopIteration, TypeError) as e:
        return out + [f"no-go: {INPUT} has no complete `compare` entry ({type(e).__name__}: {e})"]
    if data.get("margin_pct") != g["max_perf_cost_pct"]:
        out.append(f"no-go: cells judged at margin {data.get('margin_pct')}, [gate_g] max_perf_cost_pct is "
                   f"{g['max_perf_cost_pct']}")
    classes = _classes(ctx)
    if isinstance(classes, str):
        return out + [f"no-go: no gated cells: {classes}"]
    split, config_sha, _ = classes
    gated = split["gated"]
    unknown = sorted(set(cells) - {n for names in split.values() for n in names})
    if unknown:
        out.append(f"no-go: {INPUT} judges {len(unknown)} cells the grid of {CONFIG} does not have: "
                   f"{', '.join(unknown)}")
    missing = [c for c in gated if c not in cells]
    if missing:
        out.append(f"no-go: {len(missing)} of {len(gated)} gated cells have no verdict: {', '.join(missing)}")
    out += [m for c in gated if c in cells and (m := _cost(c, cells[c], g["max_perf_cost_pct"]))]
    if data.get("config_sha256") != config_sha:
        out.append(f"no-go: the cells were measured with another {CONFIG} (sha256 {data.get('config_sha256')})")
    aa = _aa_entry(ctx) or {}
    aa_data = aa.get("data") if isinstance(aa.get("data"), dict) else {}
    proto = aa_data.get("protocol")
    precision = proto.get("precision_pct") if isinstance(proto, dict) else None
    if aa.get("exit_code") != 0 or aa_data.get("config_sha256") != config_sha:
        out.append(f"no-go: no passing A/A run of this grid in {AA} (gate `bench`)")
    elif not (number(precision) and 0 < precision and 2 * precision <= g["max_perf_cost_pct"]):
        out.append(f"no-go: the A/A precision +-{precision}% cannot resolve a margin of {g['max_perf_cost_pct']}% "
                   "(it must be at most half of it)")
    else:
        held = {c.get("cell") for c in aa_data.get("cells") or [] if isinstance(c, dict) and c.get("ok") is True}
        short = [c for c in gated if c not in held]
        if short:
            out.append(f"no-go: the A/A run reached its precision in {len(gated) - len(short)} of {len(gated)} gated "
                       f"cells; not measured or imprecise: {', '.join(short)}")
    out += [f"no-go: the {arm} arm does not pass [stages.S2] against the legacy kernel" for arm in ARMS
            if not isinstance(s2, dict) or s2.get(arm) is not True]
    for lib in LIBS:
        r, c = (size.get(a, {}).get(lib) if isinstance(size, dict) and isinstance(size.get(a), dict) else None
                for a in ARMS)
        if not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in (r, c)):
            out.append(f"no-go: no size of {lib} for both arms")
        elif r > c * (1 + g["max_size_cost_pct"] / 100):
            out.append(f"no-go: size cost in {lib}: {r} bytes against {c}, above +{g['max_size_cost_pct']}%")
    if not all(isinstance(c, dict) and isinstance(c.get(a), int) and not isinstance(c.get(a), bool) and c.get(a) >= 0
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


def notes(ctx):
    """The breadth of the decision, then each reported cell with its A/B numbers and A/A interval and each
    pending cell; numbers recorded with another config are not shown. Nothing while the check is inactive
    or the config is unreadable."""
    if not ctx.exists(INPUT):
        return []
    classes = _classes(ctx)
    if isinstance(classes, str):
        return []
    split, sha, reason = classes
    try:
        data = _compare(ctx)
    except (json.JSONDecodeError, KeyError, StopIteration, TypeError):
        data = None
    cells = data.get("cells") if isinstance(data, dict) and data.get("config_sha256") == sha else None
    cells = cells if isinstance(cells, dict) else {}
    aa = _aa_entry(ctx) or {}
    aa_data = aa.get("data") if isinstance(aa.get("data"), dict) else {}
    this_config = aa.get("exit_code") == 0 and aa_data.get("config_sha256") == sha
    aa_cells = aa_data.get("cells") if this_config and isinstance(aa_data.get("cells"), list) else []
    aa_by = {c["cell"]: c for c in aa_cells if isinstance(c, dict) and isinstance(c.get("cell"), str)}
    total = sum(len(v) for v in split.values())
    out = [f"breadth: {len(split['gated'])} of the {total} cells of the grid are gated and decide; "
           f"{len(split['reported'])} reported and {len(split['pending'])} not measured cells cannot block, "
           "and a go is no evidence about them"]
    for c in split["reported"]:
        ab = (f"A/B {_verdict(cells[c])}, {_numbers(cells[c])}" if c in cells
              else f"no verdict for this config in {INPUT}")
        ci = _interval(aa_by.get(c))
        out.append(f"reported, cannot block: {c}: {ab}; A/A interval "
                   + (f"[{ci[0]:+.2f}%, {ci[1]:+.2f}%]" if ci else "none for this config"))
    out += [f"not measured, cannot block: {c} ({reason})" + (f"; its verdict in {INPUT} is ignored" if c in cells else "")
            for c in split["pending"]]
    return out
