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
"""Decision rules of `x bench` (plan B3), on paired runs of A and B.

A pair is one run of A and one of B in separate processes, in random order; its statistic is
d = ln(t_B / t_A) of the two per-run medians. A cell's estimate is the median of its d, with the
distribution-free interval [d_(k), d_(n+1-k)] for the median, k the largest whose coverage
1 - 2 P(Bin(n, 1/2) <= k - 1) is at least the confidence. Percentages are exp(x) - 1.
"""

from __future__ import annotations

import math


def median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def median_interval(xs: list[float], confidence: float) -> tuple[float, float, float] | None:
    """(low, high, coverage) of the order-statistic interval for the median; None if even k = 1 falls
    short of the confidence (too few pairs)."""
    n, s = len(xs), sorted(xs)
    best, tail = None, 0
    for k in range(1, n // 2 + 1):
        tail += math.comb(n, k - 1)
        coverage = 1 - 2 * tail / 2 ** n
        if coverage < confidence:
            break
        best = (s[k - 1], s[n - k], coverage)
    return best


def pct(x: float) -> float:
    return (math.exp(x) - 1) * 100


def calibrate_iters(t_iter: float, measure_s: float, min_iters: int, max_iters: int) -> int:
    """Timed calls per run so that one run measures about measure_s, within [min_iters, max_iters]."""
    want = measure_s / t_iter if t_iter > 0 else math.inf
    return max(min_iters, min(max_iters, math.ceil(want))) if math.isfinite(want) else max_iters


def aa_problems(name: str, d: list[float], confidence: float, precision_pct: float) -> list[str]:
    """A/A: the interval, as percentages, must lie within [-precision_pct, +precision_pct]."""
    ci = median_interval(d, confidence)
    if ci is None:
        return [f"{name}: {len(d)} pairs give no interval at confidence {confidence}"]
    if math.log1p(-precision_pct / 100) <= ci[0] and ci[1] <= math.log1p(precision_pct / 100):
        return []
    return [f"{name}: A/A interval [{pct(ci[0]):+.2f}%, {pct(ci[1]):+.2f}%] exceeds +-{precision_pct}%"]


def ab_verdict(d: list[float], confidence: float, margin_pct: float) -> str:
    """A/B: "pass" if the interval's high end is at most +margin, "fail" if its low end is above it,
    "inconclusive" otherwise or without an interval."""
    ci = median_interval(d, confidence)
    if ci is None:
        return "inconclusive"
    bound = math.log1p(margin_pct / 100)
    if ci[1] <= bound:
        return "pass"
    return "fail" if ci[0] > bound else "inconclusive"


def number(x) -> bool:
    """A finite int or float, not a bool: what a budget, margin or tolerance must be."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def ab_problems(name: str, d: list[float], confidence: float, margin_pct) -> list[str]:
    """An A/B cell that is not a pass; an inconclusive cell is not a pass (plan B3)."""
    if not number(margin_pct):
        return [f"{name}: perf margin is {margin_pct!r}, not a finite number"]
    verdict = ab_verdict(d, confidence, margin_pct)
    if verdict == "pass":
        return []
    ci = median_interval(d, confidence)
    where = f" [{pct(ci[0]):+.2f}%, {pct(ci[1]):+.2f}%]" if ci else ""
    return [f"{name}: {verdict}{where} against a margin of +{margin_pct}%"]


def run_problems(name: str, run: dict, threads: int, files: list[str]) -> list[str]:
    """A run whose driver did not report the requested threads, a full affinity mask, its times, or that
    did not map exactly the oneDAL library files of its arm (files, bench.arm_libraries)."""
    out = []
    if run.get("threads") != threads or run.get("affinity") != threads:
        out.append(f"{name}: ran with {run.get('threads')} threads on {run.get('affinity')} CPUs, not {threads}")
    if not run.get("times_s"):
        out.append(f"{name}: no timed calls")
    loaded = sorted({str(f) for f in run.get("loaded") or []})
    if loaded != sorted(files):
        out.append(f"{name}: loaded {', '.join(loaded) or 'no oneDAL library'}, not the libraries of its arm")
    return out
