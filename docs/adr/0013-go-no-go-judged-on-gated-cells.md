# 0013. Go/no-go for Rust versus C++, judged on gated cells

Status: Accepted

## Context
ADR 0012 counts every cell of the grid against a go, the cells of the `[reported]` classes of
`dev/gates/bench/covariance.toml` and those of its `[pending]` ISAs included. On `onedal-gnr` 38 of
the 60 measured cells are reported, 17 of them short of +-1 % in the A/A run at 3ac4d87d6, and 80
sse2 and avx2 cells wait for the dispatcher fix (T0.md), so no go was possible on this runner. The
owner decided on 1 Dec 2026 that gated cells decide (plan.md B6, D9). 0012 is accepted and
immutable, so this ADR restates it with that rule; the thresholds are unchanged.

## Decision
Gate G compares the Rust arm (B) with the C++ arm (A) on the Linux x86-64 runner, with the grid,
protocol and classes of `dev/gates/bench/covariance.toml` at the sha256 its passing A/A run
recorded (`dev/gates/results/T0.json`, gate `bench`), and the values of `budgets.toml` `[gate_g]`.
A gated cell is a cell of the grid whose ISA is not `[pending]` and which is in no `[reported]` class.
A go needs all of:
1. No performance cost in a gated cell: every gated cell is within the A/A precision and passes the
   A/B rule of `x bench` (`dev/gates/xlib/stats.py`) with the margin `max_perf_cost_pct`; an
   inconclusive gated cell counts as a cost. Both arms also pass `[stages.S2]` against the legacy kernel.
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

Reported cells are shown next to the decision with their A/B verdict, median and interval and their
A/A interval; pending cells are listed as not measured. Neither can block a go.

The decision is exactly as broad as the gated coverage. A go says that in each gated cell Rust is at
most 2 % slower, at the A/B rule's confidence; it is no evidence about the reported or pending cells.

## Evidence
- 2 % is the smallest margin the predeclared precision (+-1 % at 60 pairs per cell) lets the
  harness resolve; the confirming A/A run (`dev/gates/results/T0.json`) reaches it in every gated cell.
- Size: three clean builds of the pin were bit-identical (gate `baseline`); 0.1 % of
  `libonedal_core.so` is about 98 KB, room for a `no_std` runtime and panic handler.
- `x check gate_g` applies these rules to `dev/gates/results/T4c.json` and prints the reported and
  pending cells as notes; fixtures: `pass_reported_cost` (a reported cell's cost does not block),
  `fail_inconclusive_cell` (a gated one does), `fail_config_changed_after_aa`, tie, cost, go.

## Consequences
- Coverage is the lever: the gated cells grow only by a runner or protocol change fixed before a
  confirming A/A run (plan.md B6, D8); a class changed after it no longer matches the recorded sha256.
- A reported cell's regression is visible beside the decision and is the owner's to act on.
- T4a to T4c record defects and lines per arm in their results JSON from the start.
- Build time is not a gate G criterion; the stage budgets bound it for both arms.

## Supersedes
0012
