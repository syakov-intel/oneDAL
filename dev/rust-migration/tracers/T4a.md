# T4a. Covariance batch

Question: does a kernel work end to end, batch? Adds one risk: the oneDAL integration.
MKL `xsyrk` is the only O(n p^2) step, but the default mode also runs SIMD passes (T2) and the VML
and VSL shims (T3); `assume_centered` skips the centering. So this is not plumbing only.

## Do

- Dense batch covariance through the public oneDAL API at S2, called from
  `cpp/oneapi/dal/algo/covariance/backend/cpu/` without `interop::call_daal_kernel`
  ([ADR 0004](../../../docs/adr/0004-onedal-interfaces-first.md)).
- The DAAL `defaultDense` covariance class forwards to the same kernel; no new `daal/` include. An
  input table flagged `standardScoreNormalized` takes the `assume_centered` path there, as today
  (spec Notation, P16); a both-mode DAAL test sets the flag with `assumeCentered` false on data
  with nonzero column means.
- The five hyperparameters keep their effect
  (`cpp/daal/src/algorithms/covariance/covariance_impl.i:706-772`): `cpu_max_cols_batched`,
  `cpu_small_rows_threshold` and `cpu_small_rows_max_cols_batched` select the branch;
  `cpu_macro_block` and `cpu_grain_size` act on the batched branch only. Check the block-size
  override on a single-rank batch shape that takes the batched branch (p below `cpu_max_cols_batched`, and p
  below `cpu_small_rows_max_cols_batched` or n above `cpu_small_rows_threshold`); online and host
  SPMD use the defaults.
- `csr_table` input stays in scope (plan.md B2): today interop wraps it as a `CSRNumericTable` that
  the dense kernel reads in dense row blocks ([inventory](../inventory/covariance.md), section 1).
  The new path accepts it as today, and a both-mode test is added, since none exists (spec P14).
- Known behaviour kept: cov plus cor runs the kernel twice, cov plus means finalizes twice
  (plan.md, B1); a fix is a separate change with its own measured gate. Benchmark cells fix the
  result options.
- Oracle and differential tests: DAAL kernel, Rust kernel and exact-rational oracle, edge cases
  and adversarial inputs; link them from `dev/formal/covariance/spec.md` (P7, P8) and record the
  edge-case behavior in its numerical contract.

## Gate

- `x verify covariance --due T4a` exits 0: no property due by T4a is pending or failing.
- `x test` passes in both modes, with the `csr_table` and flagged DAAL input tests; `x bench` per cell within
  `[stages.S2]`, cells of the `[reported]` classes of `dev/gates/bench/covariance.toml` reported, not
  gated (T0.md); peak memory equal, with the workspace the backend allocates (plan.md B2).
- `dev/gates/results/T4a.json`.

## Kill or branch

Any gated cell regresses: fix or revert.
