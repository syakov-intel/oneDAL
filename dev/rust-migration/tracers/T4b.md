# T4b. Covariance online

Question: do partial results work end to end? Adds one risk: state that crosses kernels.

## Do

- Online `partial_compute` and `finalize_compute` at S2 on the T4a kernel.
- CPU partial states interchange both ways between the legacy and new kernels, through the
  oneDAL `partial_compute_result` and the DAAL `PartialResult`, in both modes and from a DAAL input
  flagged `standardScoreNormalized`: count 1 x 1 (`Float` in oneDAL, `size_t` in DAAL, read as the
  float type), sums 1 x p (zero with `assume_centered` or the flag), cross-product p x p, both
  triangles, centered, or raw X^T X with `assume_centered` or the flag (spec Notation). GPU
  partials (raw X^T X in both modes) are out of scope (inventory Q3).
- `csr_table` input to `partial_compute` goes through the new path as in T4a (today it reaches the
  dense kernel through `cpp/oneapi/dal/algo/covariance/backend/cpu/partial_compute_kernel_dense.cpp:56`;
  host SPMD batch takes the same path), with a both-mode test (spec P15) and a host SPMD batch test
  with `csr_table` input on each rank (`cpp/oneapi/dal/algo/covariance/test/spmd.cpp` uses homogen
  tables only).
- Exercise the slow tier once: the Lean merge theorem (extend
  `dev/formal/lean/OnedalStats/Moments.lean` to cross-products) and a TLA+ model of the merge
  protocol with TLC bounds and the model-to-code mapping; numeric harness with large offsets, as
  in PR 4014 and PR 4015. Link them from `dev/formal/covariance/spec.md` (P9 to P12).

## Gate

- `x verify covariance --slow` exits 0; the spec has no pending property and can be Accepted.
- Both-mode online tests pass, including the interchange test both ways, both modes, float and
  double, and from a DAAL input flagged `standardScoreNormalized` with `assumeCentered` false (spec
  P16), and the online and host SPMD `csr_table` tests; `dev/gates/results/T4b.json`.

## Kill or branch

Interchange fails: online stays on the legacy kernel.
