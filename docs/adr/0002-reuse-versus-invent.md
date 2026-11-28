# 0002. Reuse versus invent

Status: Accepted

## Context
New kernels need dense and sparse BLAS, LAPACK, vector math, random numbers, summary statistics,
threading, CPU dispatch, memory and small helpers. oneDAL reaches each of them through the
`service_*` layer in `cpp/daal/src/externals/`, with an MKL variant and a reference variant
(OpenBLAS, OpenRNG, in-house loops) used on ARM and RISC-V. What is used at the pin is listed in
[dev/gates/reuse-inventory.md](../../dev/gates/reuse-inventory.md), generated from the code.

## Decision
Invent only the kernel itself, and only with a spec. For everything else:

| Need | Rule for new kernels |
| --- | --- |
| Dense BLAS, LAPACK | Reuse through a C shim over `service_blas*`, `service_lapack*`; never reimplement |
| Sparse BLAS | Reuse `service_spblas*` (MKL `mkl_sparse_*` or the reference CSR loops) |
| Vector math (VML) | Reuse `service_math*`; Rust has no equivalent of matching speed |
| Random numbers | Reuse `service_rng*` (VSL streams, OpenRNG); streams stay bit-compatible |
| Summary statistics (VSL SS) | Reuse `service_stat*` first; replace only as a measured slice |
| Threading | The C entry points (`_onedal_threader_*` first); no direct TBB, no second runtime |
| CPU detection and dispatch | `cpp/oneapi/dal/detail/cpu*`, `cpp/oneapi/dal/backend/dispatcher_cpu.hpp` |
| Memory | Caller-owned buffers; kernels do not allocate |
| Helpers (sort, heap, hash table, finiteness check, distances) | Reuse when DAAL-free or cheap to free; otherwise port with the slice |
| Third-party crates | None; each needs its own ADR |
| IPP | Nothing to reuse |

Shims wrap the `service_*` layer, never MKL directly, so the MKL and reference backends both keep working.

## Evidence
- Inventory at pin 10a5e5364: [dev/gates/reuse-inventory.md](../../dev/gates/reuse-inventory.md);
  `x check inventory` fails when a fresh run of `dev/gates/tools/reuse_inventory.py` differs.
- IPP: no IPP call, include or type at the pin; `daaldep.*ipp` in `dev/make/deps.mkl.mk` names a
  code-coverage library (`libcov.a`), not IPP.
- Helpers that take `NumericTable` (pairwise distances, finiteness check) are flagged in the inventory.

## Consequences
- A slice that needs a host service that only DAAL provides adds a DAAL-free shim on the oneDAL
  side (ADR 0004); that shim is reused by later slices.
- Moving the pin regenerates the inventory; a changed row is reviewed with the pin change.
- Reimplementing a reused service, or adding a crate, needs a new ADR.

## Supersedes
None.
