# 0012. Go/no-go thresholds for Rust versus C++, at 60 pairs per cell

Status: Accepted

## Context
ADR 0003 fixed gate G's rules and proposed its values; its evidence names the predeclared precision
at 20 pairs per cell. The tuned A/A run at 7e743ffc1 reached +-1 % in 39 of 60 cells at 40 to 60
pairs (plan.md B6, D6), so the owner set 60 pairs per cell for the A/A run and for
`perf_repetitions` of S2 to S4, moved the cells of the reported classes out of T0's gate
(`dev/gates/bench/covariance.toml`, `[reported]`) and froze those stages and `[gate_g]` once the
harness passed it (plan.md B6, 30 Nov 2026). 0003 is accepted and immutable, so this ADR restates
it at 60 pairs; its rules and values are unchanged.

## Decision
Gate G compares the Rust arm (B) with the C++ arm (A) on the Linux x86-64 runner, with the grid
and protocol of `dev/gates/bench/covariance.toml` and the values of `budgets.toml` `[gate_g]`.
A go needs all of:
1. No performance cost: every cell of the grid, reported ones included, passes the A/B rule of
   `x bench` (`dev/gates/xlib/stats.py`) with the margin `max_perf_cost_pct`; an inconclusive cell
   counts as a cost. Both arms also pass `[stages.S2]` against the legacy kernel.
2. No size cost: the normalized size (`size -B` text + data + bss) of `libonedal_core.so` and
   `libonedal_core.a` built with the Rust arm exceeds the C++ arm's by at most `max_size_cost_pct`.
3. A benefit: Rust beats C++ by at least `min_benefit_pct` and by at least 3 units in one of these,
   counted the same way for both arms over T4a to T4c, kernel plus C ABI shim plus build glue, and
   is not worse by that much in the other:
   - defects: valid findings of gates (checks, tests, sanitizers) and of cross-vendor review rounds;
   - lines: non-blank, non-comment lines.
4. Rust's `unsafe` stays in `rust/ffi/` and `rust/isa/` (`rust/AGENTS.md`). This is a condition,
   not a benefit: all C++ is unchecked by construction, so counting it would let Rust win any tie.

Anything else, a tie on 3 included, is a no-go. Frozen values: `max_perf_cost_pct = 2`,
`max_size_cost_pct = 0.1`, `min_benefit_pct = 25`.

## Evidence
- 2 % is the smallest margin the predeclared precision (+-1 % at 60 pairs per cell) lets the
  harness resolve. The A/A run at 3ac4d87d6 (`dev/gates/results/T0.json`, gate `bench`) reaches it
  in all 22 gated cells and in 21 of the 38 reported ones; `x check gate_g` counts the other 17,
  and the 80 pending cells, against a go.
- Three clean builds of the pin were bit-identical (gate `baseline`), so any size difference is real;
  0.1 % of `libonedal_core.so` is about 98 KB, room for a `no_std` runtime and panic handler.
- `x check gate_g` applies these rules to T4c's comparison, `dev/gates/results/T4c.json` (inputs
  named in `dev/gates/checks/gate_g.py`), inactive until that file exists; fixtures: tie, cost, go.

## Consequences
- A cell the harness cannot resolve blocks a go, a reported one too; tuning the runner or more
  pairs is the way out, not a looser margin after the fact. On this runner the 17 reported cells
  short of +-1 % block a go until they reach it (plan.md B6, D6).
- T4a to T4c record defects and lines per arm in their results JSON from the start.
- Build time is not a gate G criterion; the stage budgets bound it for both arms.

## Supersedes
0003
