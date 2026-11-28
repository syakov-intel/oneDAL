# 0004. oneDAL interfaces first, DAAL as a thin adapter

Status: Proposed

## Context
DAAL interfaces are to be retired in favour of oneDAL interfaces; this migration must make that
easier. Today the covariance CPU path is
`cpp/oneapi/dal/algo/covariance/backend/cpu/compute_kernel_dense.cpp` ->
`interop::call_daal_kernel` -> `daal::algorithms::covariance`. `daal::` classes are public ABI used
by scikit-learn-intelex, and public partial results expose count, sum and cross-product. Counts at
the pin are in [dev/gates/reuse-inventory.md](../../dev/gates/reuse-inventory.md) (DAAL coupling).

## Decision
- New kernels are called from `cpp/oneapi/dal/algo/<algo>/backend/cpu/` directly, not through
  `interop::call_daal_kernel`. The kernel ABI takes plain buffers from `dal::table` and
  `dal::array`; no `NumericTable`.
- Services come from the oneDAL side where they exist: the exported `_onedal_threader_*` entry
  points (`cpp/oneapi/dal/detail/threading.hpp`), oneDAL CPU detection, oneDAL hyperparameters.
  A `_daal_*` or `daal::` service is used only where no oneDAL one exists, and each such use is
  listed as debt in the slice record.
- A host service that exists only on the DAAL side (BLAS, LAPACK, VML, RNG wrappers) gets a
  DAAL-free C shim on the oneDAL side, added by the first slice that needs it.
- While the DAAL public API exists, the DAAL class is a thin adapter that forwards to the same kernel.
- New code includes no `daal/` header. The count of files under `cpp/oneapi/dal` that include
  DAAL headers may only fall (check active from T0).

## Evidence
- Call path: `compute_kernel_dense.cpp` and `covariance_impl.i` at the pin.
- DAAL-include count at the pin: 101 files (reuse inventory, DAAL coupling).
- To confirm at T0: the covariance dependency and caller inventory (each DAAL header and symbol,
  file and line); this ADR becomes Accepted then.

## Consequences
- Retiring DAAL later means deleting adapters, not kernels.
- The no-regret C++ track (moving host services behind DAAL-free headers) is pulled in on demand
  and lands separately with a rebaseline.
- The `_daal_threader_reduce` path takes a C++ `daal::Reducer&` and needs a shim (T3).

## Supersedes
None.
