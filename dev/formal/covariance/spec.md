# Covariance specification

Status: draft

## Scope

Pin: `dev/gates/pin.toml`. Dense CPU covariance through the oneDAL API, float and double:
batch `compute` (T4a) and online `partial_compute` plus `finalize_compute` (T4b). Today's code:
`cpp/oneapi/dal/algo/covariance/backend/cpu/compute_kernel_dense.cpp` calls
`daal::algorithms::covariance` through `interop::call_daal_kernel`; the DAAL kernel
(`cpp/daal/src/algorithms/covariance/covariance_impl.i`) runs BLAS `xsyrk` and `xscal`, VML `vSub`,
`vAdd` and `vInvSqrtI`, VSL `xmeansOnePass`, SIMD loops and two `static_threader_reduce` passes,
steered by five hyperparameters ([inventory](../../rust-migration/inventory/covariance.md), sections 1 and 3).
Options: `bias`, `assume_centered`, result options `cov_matrix`, `cor_matrix`, `means`.
Input: a dense table, or a `csr_table`, which interop today expands into dense row blocks for the
same kernel (P14, P15). Out of scope: the DAAL CSR method, GPU, SPMD (callers are mapped at T5;
T4b also tests host SPMD batch on `csr_table` input, which reuses `partial_compute`).

Notation: data X has n rows and p columns, row x_i. Partial result (oneDAL `partial_n_rows`,
`partial_sum`, `partial_crossproduct`; DAAL `nObservations`, `sum`, `crossProduct`): n, the sums
s, and the cross-product P. By default s = sum_i x_i and P = sum_i (x_i - s/n)(x_i - s/n)^T
(centered). With `assume_centered`, or, for the DAAL `defaultDense` method, an input table flagged
`standardScoreNormalized` (DAAL API only: `covariance_dense_{batch,online}_impl.i` read the flag;
oneDAL tables never set it), the sums are not accumulated (s = 0) and P = sum_i x_i x_i^T.
On CPU, n is a 1 x 1 table (`Float` in oneDAL, `size_t` in DAAL, read and written by the kernel as
the float type, so exact up to 2^24 rows in float), s is 1 x p, and P is p x p with both triangles
written. The GPU backend stores a raw X^T X in P in both modes, so without `assume_centered` CPU
and GPU partial results differ; GPU, and interchange with it, stay out of scope.

## Numerical contract

Bitwise equality is promised only between runs with the same operation order, BLAS and ISA,
including the reduce: `_daal_static_threader_reduce` partitions statically and joins
deterministically, so the same thread count, `cpu_macro_block` and `cpu_grain_size` give the same
partition and join order (P13).
Otherwise results match the reference oracle within `accuracy_rel_tol` of the stage in
`dev/gates/budgets.toml` (unset at T0: per-dtype values come with the oracle, T4a). A reordered reduction is a contract change and is
recorded here. Edge cases (one row with `bias = false`, constant column for `cor_matrix`, NaN and
infinity) keep today's DAAL behavior, recorded at T4a.

## Properties

### P1. Definition
Statement: cov_matrix = P / (n - 1), or P / n with `bias`; means = s / n. With `assume_centered`, P = sum_i x_i x_i^T and means are zero.
Assumptions: finite inputs, n >= 2; double two-pass reference of the test fixture; DAAL-backed kernel at the pin; tolerance from `te::get_tolerance` in the fixture.
Evidence: [batch.cpp](../../../cpp/oneapi/dal/algo/covariance/test/batch.cpp), [fixture.hpp](../../../cpp/oneapi/dal/algo/covariance/test/fixture.hpp)
Run: `bazel test --config=host //cpp/oneapi/dal/algo/covariance:tests`
Tier: fast

### P2. Correlation
Statement: cor_matrix[i][j] = cov_matrix[i][j] / sqrt(cov_matrix[i][i] * cov_matrix[j][j]).
Assumptions: as P1; no constant column.
Evidence: [fixture.hpp](../../../cpp/oneapi/dal/algo/covariance/test/fixture.hpp)
Run: `bazel test --config=host //cpp/oneapi/dal/algo/covariance:tests`
Tier: fast

### P3. Online equals batch
Statement: partial_compute over any split of the rows into blocks, then finalize_compute, gives the batch result of P1 and P2.
Assumptions: as P1; splits into 1 and 10 blocks as in the test.
Evidence: [online.cpp](../../../cpp/oneapi/dal/algo/covariance/test/online.cpp)
Run: `bazel test --config=host //cpp/oneapi/dal/algo/covariance:tests`
Tier: fast

### P4. Finalize leaves the partial result unchanged
Statement: finalize_compute does not modify partial_n_rows, partial_sum or partial_crossproduct, so a partial result can be finalized again or extended.
Assumptions: as P1; splits into 1 and 3 blocks as in the test.
Evidence: [online.cpp](../../../cpp/oneapi/dal/algo/covariance/test/online.cpp)
Run: `bazel test --config=host //cpp/oneapi/dal/algo/covariance:tests`
Tier: fast

### P5. Hyperparameters are performance knobs only
Statement: any `cpu_macro_block`, `cpu_grain_size` and `cpu_max_cols_batched` give the P1 result.
Assumptions: as P1; values 140 and 1024, 1 and 4, 1 and 100000 as in the test; `cpu_max_cols_batched` 1 takes the non-batched branch, where block and grain have no effect; user values reach only single-rank batch.
Evidence: [compute_parameters.cpp](../../../cpp/oneapi/dal/algo/covariance/test/compute_parameters.cpp)
Run: `bazel test --config=host //cpp/oneapi/dal/algo/covariance:tests`
Tier: fast

### P6. Empty input is rejected
Statement: compute on an empty input table throws `domain_error`.
Assumptions: oneDAL API at the pin.
Evidence: [badargs.cpp](../../../cpp/oneapi/dal/algo/covariance/test/badargs.cpp)
Run: `bazel test --config=host //cpp/oneapi/dal/algo/covariance:tests`
Tier: fast

### P7. Exact oracle agreement
Statement: the DAAL kernel and the Rust kernel each match an exact-rational oracle within accuracy_rel_tol, including the edge cases and adversarial inputs with large offsets (as in PR 4014).
Assumptions: inputs whose sums and cross-products are exactly representable as rationals; float and double.
Evidence: pending T4a: oracle and differential test under dev/formal/covariance/numeric/
Tier: fast

### P8. Symmetry
Statement: cov_matrix and cor_matrix are bitwise symmetric: the bytes of [i][j] and [j][i] are equal (not `==`, which mixes up signed zeros and rejects NaN).
Assumptions: any input; the kernel computes one triangle and mirrors it.
Evidence: pending T4a: differential test comparing the bytes of cov[i][j] and cov[j][i] for both kernels
Tier: fast

### P9. Merge algebra
Statement: in both modes of Notation, merging (n, s, P) partial results is associative and commutative, an empty partial result is neutral, and the merge of two partials equals the partial of the concatenated rows.
Assumptions: exact arithmetic over the reals; both partials use the same `assume_centered`; extends dev/formal/lean/OnedalStats/Moments.lean (count, mean, M2) to cross-products.
Evidence: pending T4b: Lean theorem under dev/formal/covariance/lean/
Tier: slow

### P10. Merge without cancellation
Statement: the online merge of cross-products stays within accuracy_rel_tol of the oracle for data with offsets up to 1e8 in double; the s s^T / n terms of today's merge in covariance_impl.i are the open site named in dev/formal/README.md.
Assumptions: double; data 1e8 + N(0, 1e-3) streamed in 3 or more blocks, as in the PR 4015 harness.
Evidence: pending T4b: numeric harness under dev/formal/covariance/numeric/
Tier: fast

### P11. Partial-state interchange
Statement: a partial result produced by the legacy kernel continues in the Rust kernel and the reverse, with the P3 result.
Assumptions: CPU partial results as listed under Notation, both modes and a DAAL input flagged `standardScoreNormalized`, through the oneDAL and the DAAL public types (count `Float` or `size_t`).
Evidence: pending T4b: both-mode online test
Tier: fast

### P12. Merge protocol
Statement: an online or threaded merge never reads a partial result before it is written and merges each block exactly once.
Assumptions: TLC bounds and the model-to-code mapping are recorded with the model.
Evidence: pending T4b: TLA+ model under dev/formal/covariance/tla/
Tier: slow

### P13. Deterministic reduce
Statement: for a fixed thread count, `cpu_macro_block` and `cpu_grain_size`, the reduce the new kernel uses partitions the row blocks and joins the partial results exactly as `_daal_static_threader_reduce` does, so the same per-block updates give bitwise-equal sums and cross-products.
Assumptions: batched branch, default and `assume_centered` modes; thread counts 1, N and nested, as in the T3 gate.
Evidence: pending T3: reduce-shim test against `_daal_static_threader_reduce`
Tier: fast

### P14. CSR input, batch
Statement: compute on a `csr_table` gives the P1 and P2 results of the same data as a dense table.
Assumptions: as P1; float and double; legacy and new kernel (both modes); no test exists at the pin.
Evidence: pending T4a: both-mode batch test with `csr_table` input
Tier: fast

### P15. CSR input, online
Statement: partial_compute on `csr_table` blocks, then finalize_compute, gives the P3 result of the same data as dense tables.
Assumptions: as P3; float and double; legacy and new kernel (both modes); no test exists at the pin.
Evidence: pending T4b: both-mode online test with `csr_table` input
Tier: fast

### P16. Normalized DAAL input
Statement: through the DAAL API, method `defaultDense`, with `assumeCentered` false, an input table flagged `standardScoreNormalized` gives the `assume_centered` result (Notation), batch and online.
Assumptions: as P1; data with nonzero column means, so a kernel that ignores the flag gives another result; float and double; legacy and new kernel (both modes); no test exists at the pin. Other DAAL methods (`singlePassDense` takes another branch with the flag) are not migrated.
Evidence: pending T4a: both-mode DAAL batch test with a flagged input (online: T4b interchange test)
Tier: fast
