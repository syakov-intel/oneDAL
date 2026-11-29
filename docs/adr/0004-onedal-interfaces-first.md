# 0004. oneDAL interfaces first, DAAL as a thin adapter

Status: Accepted

## Context
DAAL interfaces are to be retired in favour of oneDAL interfaces; this migration must make that
easier. Today the covariance CPU path is
`cpp/oneapi/dal/algo/covariance/backend/cpu/compute_kernel_dense.cpp` ->
`interop::call_daal_kernel` -> `daal::algorithms::covariance`. `daal::` classes are public ABI used
by scikit-learn-intelex, and public partial results expose count, sum and cross-product. At the pin
the oneDAL-side threading, CPU-detection and memory headers are DAAL-free but their bodies call
DAAL, and there is no host BLAS, VML or VSL wrapper on the oneDAL side
([inventory](../../dev/rust-migration/inventory/covariance.md), section 3). Counts at the pin are in
[dev/gates/reuse-inventory.md](../../dev/gates/reuse-inventory.md) (DAAL coupling).

## Decision
- New kernels are called from `cpp/oneapi/dal/algo/<algo>/backend/cpu/` directly, not through
  `interop::call_daal_kernel`. The kernel ABI takes plain buffers from `dal::table` and
  `dal::array`; no `NumericTable`.
- New kernels depend only on oneDAL-side interfaces (DAAL-free headers): the exported
  `_onedal_threader_*` entry points (`cpp/oneapi/dal/detail/threading.hpp`), oneDAL CPU detection,
  oneDAL hyperparameters. A DAAL-free interface is not a DAAL-free implementation: each DAAL-backed
  body the kernel reaches is listed as debt in the slice record and inverted later by the
  no-regret C++ track, not bypassed. A `_daal_*` or `daal::` interface is used only where no
  oneDAL one exists, also listed as debt.
- A host service that exists only on the DAAL side (BLAS, LAPACK, VML, VSL, RNG wrappers) gets a
  DAAL-free C shim header on the oneDAL side, added by the first slice that needs it; its body may
  call the `service_*` layer (ADR 0002).
- While the DAAL public API exists, the DAAL class is a thin adapter that forwards to the same kernel.
  So is each exported `daal::...::internal` kernel class (`DAAL_EXPORT`; `libonedal` and PCA call
  them across the library boundary): S4 deletes only its legacy body. Public symbols are the full
  export list, baselined at T0 and compared at every stage, not the list the ABI check leaves after
  `.github/.abignore` suppresses `daal::...::internal`.
- New code includes no `daal/` header. The count of files under `cpp/oneapi/dal` that include
  DAAL headers may only fall (check active from T0).

## Evidence
- Call path, services and their debt: [inventory/covariance.md](../../dev/rust-migration/inventory/covariance.md)
  (T0, Windows part), sections 1 to 3; the exported kernel classes, section 4 and C8.
- DAAL-include count at the pin: 102 files (reuse inventory, DAAL coupling; reconciled in the
  inventory, section 7).
- Confirmed at T0 on Linux x86-64: `x check daal_includes` holds the count at 102
  (`budgets.toml` `[legacy]`, may only fall); `dev/gates/baselines/T0.json` records the full
  export lists, and `x build` fails a build whose list differs. `libonedal_core.so` exports 7266
  symbols, 2201 of them in `daal::...::internal` (the `.github/.abignore` pattern), 54 of them
  of `Covariance{DenseBatch,DenseOnline}Kernel`. Approved by the owner on 29 Nov 2026 (plan.md B6).

## Consequences
- Retiring DAAL later means deleting adapters, not kernels; the exported kernel classes stay until
  then (owner decision C8, plan.md B6).
- The no-regret C++ track (DAAL-free bodies behind oneDAL-side headers, host services behind
  DAAL-free headers) is pulled in on demand and lands separately with a rebaseline.
- Covariance debt at the pin: shims for `xsyrk`, `xscal`, `vSub`, `vAdd`, `vInvSqrtI`,
  `xmeansOnePass` and the reduce; bodies of threading, CPU detection, memory and the block-size
  heuristic inputs; `backend/dispatcher_cpu.hpp` includes `daal_defines.h`.
- Covariance reduces through `_daal_static_threader_reduce`, a C++ `daal::Reducer&` with a static,
  deterministic partition; the T3 shim keeps its partition and join order.

## Supersedes
None.
