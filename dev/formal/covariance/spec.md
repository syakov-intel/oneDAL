# Covariance specification

Status: draft

## Scope

Pin: `dev/gates/pin.toml`. Dense CPU covariance through the oneDAL API, float and double:
batch `compute` (T4a) and online `partial_compute` plus `finalize_compute` (T4b). Today's code:
`cpp/oneapi/dal/algo/covariance/backend/cpu/compute_kernel_dense.cpp` calls
`daal::algorithms::covariance` through `interop::call_daal_kernel`; the DAAL kernel
(`cpp/daal/src/algorithms/covariance/covariance_impl.i`) is `xsyrk`, SIMD reductions,
`static_threader_reduce` and the `denseUpdateStepBlockSize` hyperparameter.
Options: `bias`, `assume_centered`, result options `cov_matrix`, `cor_matrix`, `means`.
Out of scope: CSR input, GPU, SPMD (callers are mapped at T5).

Notation: data X has n rows and p columns, row x_i. Partial result (oneDAL `partial_n_rows`,
`partial_sum`, `partial_crossproduct`; DAAL `nObservations`, `sum`, `crossProduct`): n, the sums
s, and the cross-product P. By default s = sum_i x_i and P = sum_i (x_i - s/n)(x_i - s/n)^T
(centered). With `assume_centered` the sums are not accumulated (s = 0) and P = sum_i x_i x_i^T.

## Numerical contract

Bitwise equality is promised only between runs with the same operation order, BLAS and ISA.
Otherwise results match the reference oracle within `accuracy_rel_tol` of the stage in
`dev/gates/budgets.toml` (unset until T0). A reordered reduction is a contract change and is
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

### P5. Block size is a performance knob only
Statement: any CPU macro block size (the `denseUpdateStepBlockSize` override) gives the P1 result.
Assumptions: as P1; block sizes 140 and 1024 as in the test.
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
Assumptions: the public partial result fields and their two modes listed under Notation.
Evidence: pending T4b: both-mode online test
Tier: fast

### P12. Merge protocol
Statement: an online or threaded merge never reads a partial result before it is written and merges each block exactly once.
Assumptions: TLC bounds and the model-to-code mapping are recorded with the model.
Evidence: pending T4b: TLA+ model under dev/formal/covariance/tla/
Tier: slow
