# Gate G. Go or no-go on Linux x86-64

Question: does the Rust track continue?

## Do

- Compare T4a, T4b and T4c evidence against the thresholds frozen at T0: `[gate_g]` in
  `dev/gates/budgets.toml`, ADR 0013.
- Rust must show the predeclared minimum benefit at no performance or size cost. A tie favors C++.
- Only gated cells decide (ADR 0013): the cells of the `[reported]` classes of
  `dev/gates/bench/covariance.toml` are shown with their numbers and those of `[pending]` ISAs (none
  since deviation 7d0de1b70) listed as not measured; neither blocks. The decision is as broad as the
  gated coverage and says nothing about the other cells; the record names them.

## Gate

`x check gate_g`, a check added at T0 with ADR 0003 (now 0013), reads the results JSON files and the
thresholds and exits 0 (go) or 1 (no-go), and prints the breadth, the reported and the pending
cells as notes; without `dev/gates/results/T4c.json` it decides nothing and exits 0. Writing the
decision to `dev/gates/results/G.json`, with the notes and the sha256 of the inputs it read, is
built here, not at T0. The decision record gets a cross-vendor review.

## ADR

0008 go/no-go, Linux x86-64 first (Proposed); T6 adds one decision per platform.

## Kill or branch

No-go: the C++ track only; T5 and the slices continue with the C++ kernel, and zones stay in
bring-up mode until the owner decides. A go keeps bring-up mode until T5 switches to enforced mode.
