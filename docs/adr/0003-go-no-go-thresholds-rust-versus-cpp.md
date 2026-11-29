# 0003. Go/no-go thresholds for Rust versus C++

Status: Accepted

## Context
Gate G decides whether CPU kernels move to Rust or to modern C++ (plan B4): T4c writes the
covariance kernel in both behind the same C ABI and measures both with the same gates. The owner
decided that a tie favors C++ (plan.md, review section). Thresholds are fixed before T4a measures
anything (plan B3), and can be no finer than the harness resolves: the T0 A/A run on the Linux
x86-64 runner (`dev/gates/results/T0.json`, gate `bench`) gives each cell's noise floor.

## Decision
Gate G compares the Rust arm (B) with the C++ arm (A) on the Linux x86-64 runner, with the grid
and protocol of `dev/gates/bench/covariance.toml` and the values of `budgets.toml` `[gate_g]`.
A go needs all of:
1. No performance cost: every cell passes the A/B rule of `x bench` (`dev/gates/xlib/stats.py`)
   with the margin `max_perf_cost_pct`; an inconclusive cell counts as a cost. Both arms also pass
   `[stages.S2]` against the legacy kernel.
2. No size cost: the normalized size (`size -B` text + data + bss) of `libonedal_core.so` and
   `libonedal_core.a` built with the Rust arm exceeds the C++ arm's by at most `max_size_cost_pct`.
3. A benefit: Rust beats C++ by at least `min_benefit_pct` and by at least 3 units in one of these,
   counted the same way for both arms over T4a to T4c, kernel plus C ABI shim plus build glue, and
   is not worse by that much in the other:
   - defects: valid findings of gates (checks, tests, sanitizers) and of cross-vendor review rounds;
   - lines: non-blank, non-comment lines.
4. Rust's `unsafe` stays in `rust/ffi/` and `rust/isa/` (`rust/AGENTS.md`). This is a condition,
   not a benefit: all C++ is unchecked by construction, so counting it would let Rust win any tie.

Anything else, a tie on 3 included, is a no-go. Proposed values: `max_perf_cost_pct = 2`,
`max_size_cost_pct = 0.1`, `min_benefit_pct = 25`. They bind once the owner freezes `[gate_g]`.

## Evidence
- 2 % is the smallest margin the predeclared precision (+-1 % in every cell at 20 pairs) lets the
  harness resolve; the T0 A/A run shows in which cells this host reaches it
  (`dev/gates/results/T0.json`, gate `bench`; cells that miss it make a go impossible until the
  host or the harness is fixed, plan.md B6).
- Three clean builds of the pin were bit-identical (gate `baseline`), so any size difference is real;
  0.1 % of `libonedal_core.so` is about 98 KB, room for a `no_std` runtime and panic handler.
- `x check gate_g` applies these rules to T4c's comparison, `dev/gates/results/T4c.json` (inputs
  named in `dev/gates/checks/gate_g.py`), inactive until that file exists; fixtures: tie, cost, go.

## Consequences
- A cell the harness cannot resolve blocks a go; tuning the runner or more pairs is the way out,
  not a looser margin after the fact.
- T4a to T4c record defects and lines per arm in their results JSON from the start.
- Build time is not a gate G criterion; the stage budgets bound it for both arms.

## Supersedes
None.
