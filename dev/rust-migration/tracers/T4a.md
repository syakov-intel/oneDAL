# T4a. Covariance batch

Question: does a kernel work end to end, batch? Adds one risk: the oneDAL integration.
Covariance's hot loop is MKL `xsyrk`, so this tests plumbing, not Rust SIMD.

## Do

- Dense batch covariance through the public oneDAL API at S2, called from
  `cpp/oneapi/dal/algo/covariance/backend/cpu/` without `interop::call_daal_kernel`
  ([ADR 0004](../../../docs/adr/0004-onedal-interfaces-first.md)).
- The DAAL covariance class forwards to the same kernel; no new `daal/` include.
- The block-size override (`denseUpdateStepBlockSize`) is honored.
- Oracle and differential tests: DAAL kernel, Rust kernel and exact-rational oracle, edge cases
  and adversarial inputs; link them from `dev/formal/covariance/spec.md` (P7, P8) and record the
  edge-case behavior in its numerical contract.

## Gate

- `x verify covariance --due T4a` exits 0: no property due by T4a is pending or failing.
- `x test` passes in both modes; `x bench` per cell within `[stages.S2]`; peak memory equal.
- `dev/gates/results/T4a.json`.

## Kill or branch

Any cell regresses: fix or revert.
