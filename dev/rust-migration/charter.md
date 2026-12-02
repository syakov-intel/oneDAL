# Charter: Rust CPU backend for oneDAL

## Goal

Move oneDAL CPU algorithm kernels off DAAL, behind oneDAL interfaces, with about zero regressions
against today's DAAL-backed oneDAL. The language is decided by evidence at gate G, judged on the
gated cells only ([ADR 0013](../../docs/adr/0013-go-no-go-judged-on-gated-cells.md)): Rust, or modern
C++ (a tie favors C++). Work is tracer first, then vertical slices. The full plan, with its review
history, is [plan.md](plan.md); this charter is what an agent works from.

## Order

1. Phase E (built in this tree): the environment. Its exit gate, still pending, is a cold agent
   per vendor answering from `AGENTS.md` alone ([phase-e-exit.md](phase-e-exit.md)). Phase M
   starts after both pass.
2. Phase M: tracers in order, each adding one risk, time box about 1 to 2 days:
   [T0](tracers/T0.md), [T1](tracers/T1.md), [T2](tracers/T2.md), [T3](tracers/T3.md),
   [T4a](tracers/T4a.md), [T4b](tracers/T4b.md), [T4c](tracers/T4c.md), [gate G](tracers/G.md),
   [T5](tracers/T5.md), [T6](tracers/T6.md).
3. After gate G: slices by [slice-template.md](slice-template.md), with the Rust kernel after a go
   and the C++ kernel after a no-go.

## How to work

- Commands, invariants and zones: `AGENTS.md`, section "Rust backend". Rust code: `rust/AGENTS.md`.
- Every gate is one `x` invocation with exit code 0 or 1 and one results JSON,
  `dev/gates/results/<tracer or slice>.json`, with SHA and toolchain.
- A new rule is a check with pass and fail fixtures (`x check --fixtures`), not prose.
- Budgets and tolerances: `dev/gates/budgets.toml`, proposed at T0 and frozen by the owner before T1 measures.
- Decisions: at most one ADR per tracer or slice ([docs/adr/README.md](../../docs/adr/README.md)).
- Review: `x review` by the other vendor before a human; `x review --enforce` checks the record.
  Rounds have no cap and end only with AGREE and an accepted record at the final HEAD; `--base` and
  verification rounds: [dev/gates/README.md](../gates/README.md).
  In CI both run from a checkout of the trusted base with `--base <base SHA> --head <change SHA>`,
  so no code of the change runs where reviewer credentials are, and the record says
  `config_from = base`; enforced mode accepts only such records. That isolated CI job is deferred
  until the fork has CI; what a local review confines: [ADR 0011](../../docs/adr/0011-review-ends-only-at-agree.md).
- Zones: `x zone <paths>`; bring-up mode until T5 switches to enforced after a go at gate G
  ([ADR 0009](../../docs/adr/0009-color-zones.md)).
  Changes to would-be-red files get a reason in `dev/gates/red-zone-changes.toml` (`x zone --report`).
- A tracer ends with its results JSON, at most one ADR, an enforced review record, and no net
  growth of `AGENTS.md`.
- Nothing is pushed or opened as a PR unless the owner asks.

## Scope

"Legacy" means DAAL algorithm kernels and `NumericTable` coupling. Threading, CPU detection and
the BLAS wrappers are infrastructure to relocate, not rewrite ([ADR 0002](../../docs/adr/0002-reuse-versus-invent.md),
[ADR 0004](../../docs/adr/0004-onedal-interfaces-first.md)).

## Stages

| Stage | State | Rollback |
| --- | --- | --- |
| S1 Flag off | Rust is not built at all | n/a |
| S2 Coexistence | Both kernels linked, internal runtime switch, legacy is default | Switch |
| S3 Default on | New kernel is default, legacy still present | Switch |
| S4 Deletion | Legacy body compiled out per platform where S3 is validated, kept as fallback elsewhere | Revert commit |

A slice is done only at S4.

## Acceptance criteria

Values live in `budgets.toml` `[stages.S1]` to `[stages.S4]`.

| Metric | S1 | S2 and S3 | S4 |
| --- | --- | --- | --- |
| Public symbols (the full export list), versions, SONAME, layouts | identical | identical; no unexpected public symbols or dependencies | identical |
| Prebuilt consumers (examples, sklearnex subset) link and run | yes | yes | yes |
| Size (normalized) and clean build time | within budget | within budget | within budget |
| Accuracy | n/a | bitwise only where promised; otherwise `accuracy_rel_tol` against the oracle, with explicit edge cases | same |
| Performance | n/a | per gated cell (shape, threads, ISA, dtype; the reported classes of `dev/gates/bench/covariance.toml` are reported, not gated: T0.md), predeclared margin, repetitions, randomized pair order and confidence rule; an inconclusive cell is not a pass | same, on release artifacts |
| Peak memory, allocations, copies | n/a | equal | equal or lower |
| Existing tests | pass | pass in both modes: Bazel CPU tests and a smoke test of Make-built static and shared packages | pass |
| Legacy | n/a | no new `daal/` include | retired implementations and call sites counted; DAAL-include count lower |

The A/A run only shows the harness reaches the required precision; it does not set the allowed slowdown.

## Facts at the pin

- Covariance CPU ([inventory](inventory/covariance.md)): `compute_kernel_dense.cpp` ->
  `interop::call_daal_kernel` -> `covariance_impl.i`. MKL `xsyrk` is the only O(n p^2) step; the
  default mode adds column sums and row-block centering (SIMD), `xscal`, VML `vSub`, `vAdd`,
  `vInvSqrtI` and VSL `xmeansOnePass`, so T4 tests SIMD and vector math as well as plumbing.
  Five hyperparameters; user values reach only single-rank batch.
- Threading has C entry points on both sides (`_daal_threader_*`, exported `_onedal_threader_*`).
  Covariance uses `_daal_static_threader_reduce` over a C++ `daal::Reducer&` (static, deterministic
  partition); the oneDAL side has none, so T3 adds a shim with the same partition and join order.
- The oneDAL-side threading, CPU-detection and memory headers are DAAL-free, their bodies are not;
  there is no host BLAS, VML or VSL wrapper on the oneDAL side. Kernels depend on the interfaces;
  the bodies are debt (ADR 0004).
- CPU partial results hold a centered cross-product (raw with `assume_centered` or a DAAL input
  flagged `standardScoreNormalized`; GPU: raw in both modes, so they differ without it); the count
  is `Float` in oneDAL and `size_t` in DAAL.
- MKL use is BLAS, LAPACK, sparse BLAS, VML, VSL RNG and VSL summary statistics, each with a
  reference variant; no IPP routine ([dev/gates/reuse-inventory.md](../gates/reuse-inventory.md)).
- ISA specialization is whole-file recompilation per CPU (`makefile:505-517`).
- Make builds releases; Bazel runs the catch2 tests; neither proves the other.
- `.ci/scripts/abi_check.sh` covers `lib*.so` only and ignores `abidiff` status 4.
- 26 algorithms with CPU backends, 102 `cpp/oneapi/dal` files include DAAL headers, 1522 files in
  `cpp/daal` (inventory). `daal::` classes are public ABI used by scikit-learn-intelex.
- Cited PRs, their merge SHAs, what is applied, and `cpp/`'s one deviation (7d0de1b70): `dev/gates/pin.toml`.

## After gate G

1. An architecture document written from the evidence: decisions plus proof.
2. Slices in order of low DAAL coupling: PCA (covariance method); linear and ridge regression
   (primal and dual path of PR 3899); basic statistics (reuses the PR 4015 models); k-means; trees
   and SVM last.
3. No-regret C++ track: remaining host services (BLAS, LAPACK, VML, RNG, memory) move behind
   DAAL-free oneDAL-side headers, and the DAAL-backed bodies behind the oneDAL-side threading,
   CPU-detection and memory headers are inverted, as separate changes with an explicit rebaseline.

## Runners

Phase E runs on Windows without `cargo`, `rustc` or `bazel`; only the Windows part of T0 can run
there. Phase M runs on named runners with icx, MKL, TBB, the pinned Rust, Lean and TLC; the matrix
is in [T0](tracers/T0.md) (Linux x86-64: `onedal-gnr`; other platforms: no runner yet).

Requirement coverage: [mapping.md](mapping.md). Owner decisions still open: [plan.md](plan.md), B6.
