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
(`cells`) the A/B `verdict` and the per-run median times of its pairs, `A_s` (C++ arm) and `B_s` (Rust
arm), as x bench records them; whether each arm passes [stages.S2] (`stage_s2`), the normalized bytes of
`libonedal_core.so` and `libonedal_core.a` per arm (`normalized_bytes`), the defects and lines per arm,
and `unsafe_outside_ffi_isa`. A gated cell decides by the A/B rule of stats.ab_verdict on d = ln(B_s /
A_s) as bench.summarize computes it, with [stages.S2] perf_repetitions pairs and perf_confidence, at the
margin; its recorded verdict must agree.
The A/A entry `bench` of dev/gates/results/T0.json must have passed with that config at a precision of
at most half the margin, every gated cell within it. Only gated cells decide: notes() shows the cells of
[reported] classes with their numbers and lists the cells of [pending] ISAs; neither blocks a go.
Every message is a reason for a no-go.
"""

import json
import math

from xlib import bench, stats
from xlib.core import BUDGETS, GateError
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


def _entry(ctx, path: str, gate: str) -> dict | None:
    """The entry of a results file whose gate is `gate`; None unless the file is JSON with an entries list
    of objects only (x check results) holding exactly one such entry."""
    try:
        doc = json.loads(ctx.text(path)) if ctx.exists(path) else {}
    except json.JSONDecodeError:
        return None
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not (isinstance(entries, list) and all(isinstance(e, dict) for e in entries)):
        return None
    found = [e for e in entries if e.get("gate") == gate]
    return found[0] if len(found) == 1 else None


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


def _protocol(ctx) -> tuple[int, float] | None:
    """(pairs, confidence) of the A/B rule: [stages.S2] perf_repetitions and perf_confidence, if valid."""
    s2 = ctx.budgets().get("stages", {}).get("S2", {})
    n, conf = s2.get("perf_repetitions"), s2.get("perf_confidence")
    ok = isinstance(n, int) and not isinstance(n, bool) and n > 0 and number(conf) and 0 < conf < 1
    return (n, conf) if ok else None


def _verdict(v) -> str:
    return str(v.get("verdict", "no verdict")) if isinstance(v, dict) else "no verdict"


def _time(x) -> bool:
    """A per-run median time as bench.parse_run accepts one (stats.number and above 0): an int or float, finite
    as a float, so an int beyond the float range is no time; the value itself is divided uncast."""
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return False
    try:
        return math.isfinite(x) and x > 0
    except OverflowError:
        return False


def _pairs(v) -> list | None:
    """d = math.log(B_s / A_s) per pair, the expression of bench.summarize on the values as recorded (no
    cast), if the cell holds as many valid times of each arm and every quotient is a positive finite
    float; else None, as for a quotient that would raise there."""
    a, b = (v.get(k) if isinstance(v, dict) else None for k in ("A_s", "B_s"))
    if not (isinstance(a, list) and isinstance(b, list) and a and len(a) == len(b) and all(map(_time, a + b))):
        return None
    try:
        q = [y / x for x, y in zip(a, b)]
    except OverflowError:
        return None
    return [math.log(r) for r in q] if all(0 < r < math.inf for r in q) else None


def _cost(name: str, v, margin, protocol: tuple[int, float]) -> str | None:
    """Why a gated cell is a cost: its pairs are missing or not the protocol's count, the A/B rule on them
    is not a pass, or its recorded verdict disagrees with them."""
    d, (n, conf) = _pairs(v), protocol
    where = f"no-go: performance cost in gated cell {name}"
    if d is None:
        return f"{where} (no valid pair times A_s and B_s)"
    if len(d) != n:
        return f"{where} ({len(d)} pairs, [stages.S2] perf_repetitions is {n})"
    got = stats.ab_verdict(d, conf, margin)
    if got != "pass":
        return f"{where} ({got}; an inconclusive gated cell counts)"
    if _verdict(v) != got:
        return f"{where} (recorded verdict {_verdict(v)}, but its pairs give {got})"
    return None


def _numbers(v, protocol, margin) -> str:
    d = _pairs(v)
    if d is None or protocol is None:
        return f"recorded {_verdict(v)}, no valid pair times"
    ci = stats.median_interval(d, protocol[1])
    shown = f"[{stats.pct(ci[0]):+.2f}%, {stats.pct(ci[1]):+.2f}%]" if ci else "none"
    return (f"{stats.ab_verdict(d, protocol[1], margin)} (recorded {_verdict(v)}), median "
            f"{stats.pct(stats.median(d)):+.2f}%, interval {shown}, {len(d)} pairs")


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
    data = (_entry(ctx, INPUT, "compare") or {}).get("data")
    keys = ("cells", "stage_s2", "normalized_bytes", "defects", "lines", "unsafe_outside_ffi_isa")
    if not (isinstance(data, dict) and all(k in data for k in keys) and isinstance(data["cells"], dict)):
        return out + [f"no-go: {INPUT} has no complete `compare` entry (data with {', '.join(keys)}; cells an object)"]
    cells, s2, size = data["cells"], data["stage_s2"], data["normalized_bytes"]
    defects, lines, unsafe = data["defects"], data["lines"], data["unsafe_outside_ffi_isa"]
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
    protocol = _protocol(ctx)
    if protocol is None:
        out.append(f"no-go: {BUDGETS} [stages.S2] has no A/B protocol (perf_repetitions a positive integer, "
                   "perf_confidence between 0 and 1)")
    else:
        out += [m for c in gated if c in cells and (m := _cost(c, cells[c], g["max_perf_cost_pct"], protocol))]
    if data.get("config_sha256") != config_sha:
        out.append(f"no-go: the cells were measured with another {CONFIG} (sha256 {data.get('config_sha256')})")
    aa = _entry(ctx, AA, "bench") or {}
    aa_data = aa.get("data") if isinstance(aa.get("data"), dict) else {}
    proto = aa_data.get("protocol")
    precision = proto.get("precision_pct") if isinstance(proto, dict) else None
    if aa.get("exit_code") != 0 or aa_data.get("config_sha256") != config_sha:
        out.append(f"no-go: no passing A/A run of this grid in {AA} (gate `bench`)")
    elif not (number(precision) and 0 < precision and 2 * precision <= g["max_perf_cost_pct"]):
        out.append(f"no-go: the A/A precision +-{precision}% cannot resolve a margin of {g['max_perf_cost_pct']}% "
                   "(it must be at most half of it)")
    else:
        rows = aa_data.get("cells") if isinstance(aa_data.get("cells"), list) else []
        held = {c["cell"] for c in rows if isinstance(c, dict) and isinstance(c.get("cell"), str) and c.get("ok") is True}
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
    """The breadth of the decision, then each reported cell with the A/B rule on its pairs and its A/A
    interval, and each pending cell; numbers recorded with another config are not shown. Nothing while
    the check is inactive or the config is unreadable."""
    if not ctx.exists(INPUT):
        return []
    classes = _classes(ctx)
    if isinstance(classes, str):
        return []
    split, sha, reason = classes
    g = ctx.budgets().get("gate_g", {})
    margin = g.get("max_perf_cost_pct") if number(g.get("max_perf_cost_pct")) else None
    protocol = _protocol(ctx) if margin is not None else None
    data = (_entry(ctx, INPUT, "compare") or {}).get("data")
    cells = data.get("cells") if isinstance(data, dict) and data.get("config_sha256") == sha else None
    cells = cells if isinstance(cells, dict) else {}
    aa = _entry(ctx, AA, "bench") or {}
    aa_data = aa.get("data") if isinstance(aa.get("data"), dict) else {}
    this_config = aa.get("exit_code") == 0 and aa_data.get("config_sha256") == sha
    aa_cells = aa_data.get("cells") if this_config and isinstance(aa_data.get("cells"), list) else []
    aa_by = {c["cell"]: c for c in aa_cells if isinstance(c, dict) and isinstance(c.get("cell"), str)}
    total = sum(len(v) for v in split.values())
    out = [f"breadth: {len(split['gated'])} of the {total} cells of the grid are gated and decide; "
           f"{len(split['reported'])} reported and {len(split['pending'])} not measured cells cannot block, "
           "and a go is no evidence about them"]
    for c in split["reported"]:
        ab = f"A/B {_numbers(cells[c], protocol, margin)}" if c in cells else f"no verdict for this config in {INPUT}"
        ci = (aa_by.get(c) or {}).get("interval_pct")
        ok = isinstance(ci, list) and len(ci) == 2 and all(number(x) and x > -100 for x in ci) and ci[0] <= ci[1]
        out.append(f"reported, cannot block: {c}: {ab}; A/A interval "
                   + (f"[{ci[0]:+.2f}%, {ci[1]:+.2f}%]" if ok else "none for this config"))
    out += [f"not measured, cannot block: {c} ({reason})" + (f"; its verdict in {INPUT} is ignored" if c in cells else "")
            for c in split["pending"]]
    return out
