# Gate G. Go or no-go on Linux x86-64

Question: does the Rust track continue?

## Do

- Compare T4a, T4b and T4c evidence against the thresholds frozen at T0: `[gate_g]` in
  `dev/gates/budgets.toml`, ADR 0003.
- Rust must show the predeclared minimum benefit at no performance or size cost. A tie favors C++.

## Gate

`x check gate_g`, a check added at T0 with ADR 0003, reads the results JSON files and the
thresholds and exits 0 (go) or 1 (no-go). Checks only read (`dev/gates/README.md`), so gate G
records that decision, the check's messages and the SHAs of its inputs in `dev/gates/results/G.json`.
The decision record gets a cross-vendor review.

## ADR

0008 go/no-go, Linux x86-64 first (Proposed); T6 adds one decision per platform.

## Kill or branch

No-go: the C++ track only; T5 and the slices continue with the C++ kernel, and zones stay in
bring-up mode until the owner decides. A go keeps bring-up mode until T5 switches to enforced mode.
