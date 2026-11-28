# T4b. Covariance online

Question: do partial results work end to end? Adds one risk: state that crosses kernels.

## Do

- Online `partial_compute` and `finalize_compute` at S2 on the T4a kernel.
- Partial states (`nObservations`, `sum`, `crossProduct`) interchange both ways between the
  legacy and Rust kernels.
- Exercise the slow tier once: the Lean merge theorem (extend
  `dev/formal/lean/OnedalStats/Moments.lean` to cross-products) and a TLA+ model of the merge
  protocol with TLC bounds and the model-to-code mapping; numeric harness with large offsets, as
  in PR 4014 and PR 4015. Link them from `dev/formal/covariance/spec.md` (P9 to P12).

## Gate

- `x verify covariance --slow` exits 0; the spec has no pending property and can be Accepted.
- Both-mode online tests pass; `dev/gates/results/T4b.json`.

## Kill or branch

Interchange fails: online stays on the legacy kernel.
