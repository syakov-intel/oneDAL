# Plan: Rust CPU backend for oneDAL, built in an agentic-first fork

## Context

`C:\sources\oneDALRUST\prompt-review-and-tracer-plan.md` reviewed the original "DAAL Legacy
Elimination and Rust CPU Backend" prompt: a good charter, a poor work order. This plan replaces it
and has two equal parts:

- **Part A, agentic setup and rules.** The repository is usable by agents from its own contents: decisions, conventions, build, test, benchmark, correctness, review and zoning are explicit, discoverable and checked, and do not grow with each increment.
- **Part B, the migration.** Tracer-first, incremental vertical slices with scripted gates and ~0 regressions versus today's DAAL-backed oneDAL, with an explicit Rust versus modern C++ decision.

Order: Part A lands first (Phase E); Part B (Phase M) starts only after the Phase E gate passes.

Decisions taken with you: the directory becomes a **fork clone of `uxlfoundation/oneDAL`**;
correctness is **tiered**; **color zoning** follows oneDAL PR 3938; **automated review by a
different-vendor model** is mandatory. This plan itself was reviewed that way (last section).

Sources: Nikolay Petrov, ML Team chat, 12 and 17 Nov 2026, oneDAL PR 4015 (open draft,
`dev/formal/`): TLA+ model of the merge protocol, Lean 4 proofs of the merge algebra, numeric replica
against exact rationals; it found the precision bug fixed in PR 4014. PR 3938 (icfaust, open):
`#blue|#green|#yellow|#red` suffixes in `CODEOWNERS` plus an `inform_ai_level` workflow.

---

# Part A. Agentic setup and rules

## A1. Where knowledge lives

| Knowledge | Home | Growth control |
|---|---|---|
| How to build, test, benchmark, verify, review | `dev/gates/x <verb>` | Docs only name the verb; CI runs the same verbs |
| Checkable rules | `x check` plus `dev/gates/budgets.toml` | A rule is added as a check, not a paragraph |
| Why (decisions that cannot be a check) | `docs/adr/NNNN-*.md` | One decision per file, 60 lines, stable path forever; status and supersession shown in the index |
| Where to look | `AGENTS.md`, router only | 150 lines |
| What an algorithm must do | `dev/formal/<algo>/spec.md` | One per algorithm |
| Evidence | `dev/gates/results/*.json` | One small file per tracer or slice, with SHA and toolchain |

## A2. Layout (additions to the fork)

```
AGENTS.md                  upstream file + short "Rust backend" router section; CLAUDE.md imports it
rust/AGENTS.md             rules for Rust code: unsafe policy, FFI, no_std, naming
rust/kernels/<algo>/       safe kernel code
rust/ffi/, rust/isa/       unsafe C shims and ISA dispatch, separate so they zone separately
docs/adr/                  README (template, rules, index), NNNN-title.md
dev/formal/<algo>/         spec.md, lean/, tla/, numeric/        (layout of PR 4015)
dev/gates/x                build | test | bench | verify <algo> | check | zone <paths> | review
dev/gates/budgets.toml     budgets and tolerances, one frozen set per stage
.github/CODEOWNERS         color-zone lines for all new paths
```

## A3. Rules

**AGENTS.md.** The `x` verbs, the hard invariants, links. No rationale, no history.

**ADRs.** Template: Status, Context, Decision, Evidence, Consequences, Supersedes. Accepted ADRs are
immutable and never move. Write one only when a decision constrains future work and cannot be a
check. At most one per tracer or slice.

| ADR | Written at |
|---|---|
| 0001 Agentic-first process, budgets, cross-vendor review | E4 |
| 0002 Reuse versus invent | E4 |
| 0003 Go/no-go thresholds for Rust versus C++ (predeclared); superseded at 60 pairs by 0012, then by 0013 (gated cells decide) | T0 |
| 0004 Interface direction: oneDAL interfaces first, DAAL as a thin adapter | E4, confirmed T0 |
| 0005 Rust runtime, panic policy and link model | T1 |
| 0006 ISA specialization strategy | T2 |
| 0007 Threading, reduction and BLAS through a C shim | T3 |
| 0008 Go/no-go per platform | gate G, then per platform in T6 |
| 0009 Color zones, promotion rule, switch to enforced mode | drafted E6, final T5 |

**Reuse versus invent (ADR 0002).** My first draft derived this from the prompt's constraints, not
from the code. It is now based on an inventory of the local checkout (October fork; E4 regenerates
it at the pinned SHA and commits it as the table agents consult).

| Need | What oneDAL uses today | Rule for new kernels |
|---|---|---|
| Dense BLAS | MKL or OpenBLAS via `service_blas*`: syrk, gemm, gemv, symm, syr, axpy | Reuse through a C shim; never reimplement |
| LAPACK | potrf/potrs/potri/pptrf, syevd/syevr, gesvd, geqrf/geqp3/orgqr/ormqr/gerqf/ormrq, getrf/getrs, trtrs | Reuse |
| Sparse BLAS | `mkl_sparse_*` (create_csr, mv, mm, spmmd) with a reference fallback | Reuse |
| Vector math (VML) | exp, log, log1p, powx, sqrt, invsqrt, tanh, erf, erfinv, cdfnorminv, ceil | Reuse; Rust has no equivalent of matching speed |
| RNG | VSL streams (leapfrog, skip-ahead, save/load), OpenRNG and reference backends | Reuse; streams must stay bit-compatible |
| Summary statistics (VSL SS) | low-order moments, sum and variance, quantiles, sort, outlier detection | Reuse first; replace only as a measured slice |
| Threading | TBB behind C entry points: parallel for, reduce, deterministic reduce, sort, thread-local storage, arena and thread limits, mutex | Reuse the entry points; no direct TBB, no second runtime |
| CPU detection and dispatch | `oneapi/dal/detail/cpu*`, `backend/dispatcher_cpu.hpp` | Reuse |
| Memory | `service_memory`, scalable allocation | Caller-owned buffers; kernels do not allocate: the oneDAL backend allocates the fixed workspace, the T3 reduce shim the per-instance scratch (B2) |
| Helpers | sort, heap, hash table, finiteness check, pairwise distances (listed in the checkout's `AGENTS-reuse-section.md`) | Reuse when DAAL-free or cheap to free; otherwise port with the slice |
| Third-party crates | none | None by default; one needs an ADR |
| IPP | No routine use found; `daaldep.ipp` in the makefile is a leftover variable | Nothing to reuse; confirm at the pinned SHA |

Every backend has an MKL variant and a reference variant (OpenBLAS, OpenRNG) for ARM and RISC-V, so
shims wrap the `service_*` layer, never MKL directly. Invent only the kernel itself, and only with a spec.

**Interface direction (ADR 0004).** DAAL interfaces are to be retired in favour of oneDAL
interfaces, and this migration must make that easier, not harder.

- New kernels are reached from `oneapi/dal/algo/<algo>/backend/cpu/` directly, not through `interop::call_daal_kernel`. The kernel ABI takes plain buffers taken from `dal::table` and `dal::array`; no `NumericTable`.
- New kernels depend only on oneDAL-side interfaces (DAAL-free headers): the exported `_onedal_threader_*` entry points (`oneapi/dal/detail/threading.hpp`), oneDAL CPU detection, oneDAL hyperparameters, `dal::array`. A DAAL-free interface is not a DAAL-free implementation: at the pin the threading, CPU-detection and memory bodies call DAAL (B1). Each DAAL-backed body the kernel reaches is listed as debt and inverted by the no-regret C++ track; a `_daal_*` or `daal::` interface is used only where no oneDAL one exists, also as debt.
- Where a host service exists only on the DAAL side (host BLAS, LAPACK, VML, VSL, RNG wrappers; `backend/primitives` is mostly GPU), the slice that needs it adds a DAAL-free C shim on the oneDAL side, whose body may call the `service_*` layer. This is the no-regret track, pulled in on demand.
- While the DAAL public API exists, the DAAL class is a thin adapter that forwards to the same kernel, and so is each exported `daal::...::internal` kernel class (`DAAL_EXPORT`; covariance: `CovarianceDense{Batch,Online}Kernel`): at S4 only its legacy body is deleted, so the full export list stays identical. Retiring DAAL later means deleting adapters, not kernels.
- New code includes no `daal/` header. `x check` counts DAAL includes under `oneapi/dal` (102 files at the local checkout) and the count may only fall.

**Correctness (tiered, after PR 4015).** Per algorithm:

1. `spec.md`, every slice: numbered properties. Each links to runnable evidence (a test, a proof, or a model run), not just a test name, and states its assumptions.
2. Reference oracle, every slice: exact rationals where the result is representable (sums, cross-products, merges); a high-precision reference with residual or subspace checks where it is not (eigensystems). Adversarial inputs as in PR 4014. Differential test of DAAL kernel, Rust kernel and oracle.
3. Lean 4 only for algebraic identities (merge, finalize); reuse `Moments.lean`. The spec records the assumptions the proof makes.
4. TLA+ only where there is a protocol (online or distributed merge, threaded reduce). The spec records the TLC bounds and the model-to-code mapping.
5. `x check` fails if a property has no linked evidence.

`x verify <algo>` runs 1, 2, 5 in the fast loop. Lean and TLA+ are a slower gate, pinned, required
only when the spec, model or merge code changes. Stated limits: Lean proves the algebra over reals
under its assumptions; TLC checks the configured model; neither checks the native code. Memory
safety: sanitizer and stress tests at the C++/Rust boundary; Miri is an optional pinned-nightly
developer tool on FFI-free kernels ("stable only" applies to shipped builds).

**Cross-vendor automated review.** Every change is reviewed by a model from a different vendor than
the one that wrote it, before a human looks at it.

- `x review` runs the other vendor's CLI read-only on the diff, with charter, relevant ADRs and spec as context.
- The review record is **not committed in the reviewed tree**. It is a CI artifact and PR comment bound to base SHA plus diff hash, and is void when the diff changes.
- Rounds have no cap: a review runs until the other-vendor reviewer returns AGREE and `x review --enforce` accepts the record at the final HEAD. Fixes are re-reviewed by verification rounds of the fix-only diff, chained back to a full round (`dev/gates/README.md`).
- Each finding is fixed, or rebutted and the rebuttal accepted by a verification round; a dismissal settles nothing (ADR 0011). The enforcement check runs from the trusted base branch, not from PR code, and rejects a missing, stale or same-vendor record. Its rejection logic is tested with fixed recorded fixtures; a live seeded-defect run is a smoke test only, since model output is not deterministic.
- Outbound context is limited to the diff and public repository files; reviewer credentials are isolated from PR code.
- Models are disclosed in the PR description (PR 3938 policy). It does not replace the human step a zone requires.

**Color zones (PR 3938).** Blue: AI with minimal oversight. Green: AI with added testing. Yellow: AI
with manual verification by the submitter. Red: AI not allowed.

| Path | Zone |
|---|---|
| `rust/kernels/<algo>/` with complete evidence | green |
| `rust/kernels/<algo>/` otherwise; `rust/ffi/`, `rust/isa/` | yellow |
| `dev/gates/x` and checks; `AGENTS.md`; `docs/adr/`; `dev/formal/<algo>/spec.md` | yellow |
| `dev/formal/**/{lean,tla,numeric}` | green |
| `dev/gates/budgets.toml`, baselines, tolerances; `.github/CODEOWNERS` | red |

- `CODEOWNERS` only requests reviews; it does not enforce zones. Enforcement is `x zone` run in CI from the trusted base. E6 also verifies GitHub accepts the file (owners have write access in the fork) and tests last-match precedence.
- **Bring-up mode (Phase E through gate G).** The work is experimental, so AI may change every zone, including red. Zones are recorded and `x zone` reports them, but nothing is blocked. Every change to a would-be-red file (budgets, baselines, tolerances, `CODEOWNERS`) is listed in a report to you with old value, new value and reason, so loosened gates are visible.
- **Enforced mode (after a go at gate G).** Once the proof of concept is accepted for replacing main oneDAL, red becomes binding: a named human lands those files. The switch is one setting in `budgets.toml`, recorded in ADR 0009.
- Promotion to green is per algorithm, by ADR and a `CODEOWNERS` line. New code defaults to yellow. Zoning of all new paths is complete at T5.

**Anti-rot checks, activated when their inputs exist.**

| Check | Active from |
|---|---|
| Doc budgets, links, ADR index, no unowned paths, zone, review record | Phase E |
| Spec evidence links | E5 (tested on fixtures, not on the live draft) |
| Symbol, ABI, size, build-time budgets; DAAL-include count under `oneapi/dal` only falls | T0 |
| Format, lints, unsafe needs `SAFETY:`, dependency allowlist | T1 |
| Retired implementations and call sites per slice | T5 |

Deferred until the first slice shows they pay off: a numeric unsafe-count ratchet and any automation of zone promotion.

## A4. Phase E steps (no Rust, no migration code)

| Step | Delivers | Gate |
|---|---|---|
| E1 Fork and pin | Fork clone, branch, pinned SHA; upstream merge SHAs of the cited PRs recorded; 3938 and the 4015 layout cherry-picked if unmerged | Ancestry or patch-equivalence check per PR |
| E2 Entry point | `x` with all verbs; unimplemented ones fail with "see tracer Tn" | `x check` runs the checks active so far |
| E3 Router and rules | `AGENTS.md` section, `rust/AGENTS.md`, `CLAUDE.md`, `budgets.toml` skeleton | Line budgets, link check |
| E4 Decisions | ADR README, ADR 0001, 0002, 0004; reuse inventory regenerated at the pinned SHA by a script | Index matches files; inventory script is reproducible |
| E5 Correctness scaffold | `dev/formal/_template/`, covariance `spec.md` draft, evidence-link check | Fixture with an unlinked property fails; fixture with links passes |
| E6 Zones | `x zone` in bring-up mode, `CODEOWNERS` lines, red-zone change report | GitHub accepts the file; precedence fixtures pass; a fixture change to a red file appears in the report |
| E7 Review | `x review` for Codex CLI and Claude CLI; record format; enforcement check | Fixture records: stale, missing and same-vendor are rejected |
| E8 Process prompts | `charter.md`, `tracers/*.md`, `slice-template.md` | Mapping table covers every requirement of the original prompt |

**Phase E exit gate.** A discoverability check, not build validation: a fresh agent given only the
repository answers from `AGENTS.md` how to build, test, benchmark and verify covariance, whether it
may add a crate, which zone a file is in, how review works; and breaks and repairs one rule under
`x check`. Run once with Claude and once with Codex. Phase E runs on this Windows machine.

---

# Part B. Migration

## B1. Verified facts

- Covariance CPU path, with path:line in [inventory/covariance.md](inventory/covariance.md) (T0, Windows part): `cpp/oneapi/dal/algo/covariance/backend/cpu/compute_kernel_dense.cpp` calls `daal::algorithms::covariance` through `interop::call_daal_kernel`. In `covariance_impl.i`, `xsyrk` is the only O(n p^2) step. By default (neither `assume_centered` nor normalized input) the batched branch adds a deterministic reduce for column sums and centers each row block before its `xsyrk`; the non-batched branch takes VSL `xmeansOnePass`, centers a full n x p copy with VML `vSub` and turns the means back into sums with BLAS `xscal`; online merge uses VML `vAdd`, correlation VML `vInvSqrtI`; SIMD loops and `threader_for` throughout. `assume_centered`, or a DAAL input table flagged `standardScoreNormalized`, skips the sums and the centering.
- Five hyperparameters (`cpu_macro_block`, `cpu_grain_size`, `cpu_max_cols_batched`, `cpu_small_rows_threshold`, `cpu_small_rows_max_cols_batched`): the last three select the branch (`covariance_impl.i:738`), block and grain act on the batched branch only, and user values reach only single-rank batch; online and host SPMD use the defaults.
- Threading has C entry points on both sides: `_daal_threader_*` and exported `_onedal_threader_*`. Covariance reduces with `_daal_static_threader_reduce` (`tbb::parallel_deterministic_reduce`, static partitioner) over a C++ `daal::Reducer&`; the oneDAL side has no such reduce, so a shim must keep its partition and join order, which set the rounding.
- The oneDAL-side threading, CPU detection and memory headers are DAAL-free, their bodies call DAAL (`interop/threading.cpp`, `detail/cpu.cpp`, `detail/memory_impl_host.cpp`); `backend/dispatcher_cpu.hpp` includes `daal_defines.h`. There is no host BLAS, VML or VSL wrapper on the oneDAL side.
- Covariance debt (inventory section 3): shims for BLAS `xsyrk`, `xscal`, VML `vSub`, `vAdd`, `vInvSqrtI`, VSL `xmeansOnePass` and the static reduce; DAAL-backed bodies of threading, CPU detection, memory and the block-size heuristic inputs; the `dispatcher_cpu.hpp` include.
- Partial results (CPU): count 1 x 1 (`Float` in oneDAL, `size_t` in the DAAL `PartialResult`), sums 1 x p, cross-product p x p centered (raw with `assume_centered` or a DAAL input flagged `standardScoreNormalized`). The GPU backend stores a raw X^T X in the same public type in both modes, so the two differ without `assume_centered`.
- oneDAL accepts a `csr_table` for dense covariance (batch, online, host SPMD): interop wraps it as a `CSRNumericTable`, which the dense kernel reads in dense row blocks; no test covers it.
- Callers beyond oneDAL covariance: oneDAL PCA (batch through the DAAL public `covariance::Batch`, online through the kernel classes); DAAL PCA batch, online and distributed; DAAL EM's public parameter holds a covariance object; CSR, distributed, `singlePassDense` and `sumDense` share the dense helpers.
- Known behaviour: cov plus cor runs the batch kernel twice, cov plus means runs finalize twice (`compute_kernel_dense.cpp:139-173`, `finalize_compute_kernel_dense.cpp:72-131`).
- No IPP routine use was found; MKL use is BLAS, LAPACK, sparse BLAS, VML, VSL RNG and VSL summary statistics, each with a reference (OpenBLAS, OpenRNG) variant.
- ISA specialization today is whole-file recompilation per CPU (`makefile:496-506`).
- Make builds releases; Bazel runs the catch2 tests. They are separate builds; neither proves the other.
- `abi_check.sh` covers ELF shared libraries only and tolerates status 4.
- Scale: 26 algorithms with CPU backends, 102 `oneapi/dal` files including DAAL headers, about 1,500 files in `cpp/daal`.
- `daal::` classes are public ABI consumed by scikit-learn-intelex; public partial results expose count, sum and cross-product.
- Of the 11 PRs the prompt cites, 10 are merged, 3693 is open; 3988 and 3999 are narrower than described.
- To confirm in T2: which AVX-512 intrinsics are stable at the pinned Rust (the reviewer states many stabilized in 1.89); SVE and RISC-V vector status; no general stable fast-math.

## B2. Invariants and stages

- Shipped builds use stable Rust only; no Rayon or other runtime; no new BLAS; C ABI only; no `target-cpu=native`; consumers need no Rust toolchain.
- Tracer Rust: `no_std`, zero third-party crates, caller-owned buffers, `panic=abort` with a specified panic handler, no unwinding across the ABI.
- Kernels do not allocate (ADR 0002). The kernel reports the size of its fixed workspace (covariance: the centered n x p copy, the online p x p partial and p sums, the correlation diagonal) and the oneDAL backend allocates it; the T3 reduce shim creates each reducer instance's scratch (covariance: a p x p cross-product, with centering also p sums, p means and a rows x p block) in `create()` with the legacy allocator and passes it to the kernel's update and join callbacks. Peak memory must equal the legacy's (B3); the shim's allocator is a DAAL-backed body (debt).
- `csr_table` input to dense covariance stays supported (batch, online, host SPMD batch): the new path accepts it as today, where interop expands it into dense row blocks (B1); T4a and T4b add the test the pin lacks.
- oneDAL interfaces first (A3, ADR 0004): kernels sit behind `oneapi::dal`, take plain buffers, and depend only on oneDAL-side interfaces; DAAL-backed bodies behind them are debt. The DAAL public API stays for now as a thin adapter onto the same kernel.
- A reduction keeps the legacy partition and join order (same thread count, block and grain give the same rounding) unless the spec records the change.
- Shims cover every service the kernel uses, not only its hot loop.
- Known behaviours of the legacy path (B1) are kept; fixing one is a separate change with its own measured gate.
- "Legacy" means DAAL algorithm kernels and NumericTable coupling. Threading, CPU detection and BLAS wrappers are infrastructure to relocate, not rewrite.

| Stage | State | Rollback |
|---|---|---|
| S1 Flag off | Rust is not built at all | n/a |
| S2 Coexistence | Both kernels linked, internal runtime switch, legacy is default | Switch |
| S3 Default on | New kernel is default, legacy still present | Switch |
| S4 Deletion | Legacy body removed **per platform**: compiled out where S3 is validated, kept as the fallback elsewhere | Revert commit |

A slice is done only at S4.

## B3. Acceptance criteria

| Metric | S1 | S2 and S3 | S4 |
|---|---|---|---|
| Public symbols, versions, SONAME, layouts | identical | identical; no unexpected public symbols or dependencies | identical |
| Prebuilt consumers (examples, sklearnex subset) link and run | yes | yes | yes |
| Size (normalized metric) and clean build time | within S1 budget | within S2/S3 budget | within S4 budget |
| Accuracy | n/a | bitwise only where promised (same operation order, reduction partition and join order, BLAS and ISA); otherwise stated tolerance against the reference oracle, with explicit edge cases | same |
| Performance | n/a | per gated cell (shape, threads, ISA, dtype; reported classes are reported, not gated: B6, D6); predeclared margin, repetitions, randomized pair order and confidence rule; an inconclusive cell is not a pass | same, on final release artifacts |
| Peak memory, allocations, copies | n/a | equal (the backend and the reduce shim own the scratch, B2) | equal or lower |
| Existing tests | pass | pass in both modes, Bazel CPU tests plus smoke test of Make-built static and shared packages | pass |
| Legacy | n/a | no new `daal/` include | retired implementations and call sites counted; DAAL-include count lower |

Public symbols means the full export list of each library, including the exported `daal::...::internal`
kernel classes that `.github/.abignore` hides from the ABI check; T0 baselines it and every stage
compares it (A3, ADR 0004).

Budgets are frozen per stage in `budgets.toml` before measuring. The A/A run only shows the harness
reaches the required precision; it does not set the acceptable slowdown. Every gate is one `x`
invocation with exit code 0 or 1 and one results JSON.

## B4. Tracer ladder (each adds one risk; time box about 1 to 2 days)

| Tracer | Question | Automatic gate | Kill or branch |
|---|---|---|---|
| T0 Baseline, no Rust | Can we measure? | Pinned SHA builds in Make and Bazel; the full export list, ABI, size, build time, peak memory, covariance and PCA tests recorded; harness reaches the predeclared precision; go/no-go thresholds and stage budgets frozen; runner matrix named | Harness cannot reach precision: fix first |
| T1 Link | Can a Rust staticlib live inside `libonedal_core`? | S1 equals baseline; flag on: no unexpected public symbols or dependencies, no unwinding across ABI, static and shared link, size within budget; same source list and flags in Make and Bazel | Cannot hide the runtime: stop |
| T2 ISA probe | Which specialization strategy? | Non-BLAS loops: covariance's column sums and row-block centering, sums of squares, min/max; candidates: per-ISA recompilation, function-level `target_feature` with runtime dispatch, explicit `core::arch` intrinsics; SSE2/AVX2/AVX-512 by f32/f64; intrinsics compile-probed at the pinned Rust; reachable baseline code audited; run on real or VM-limited feature tiers; strict-order and explicit-SIMD variants measured separately against the icx C++ loop | Rust cannot match on stable: SIMD kernels stay C++, including covariance's default-mode passes in T4 |
| T3 Services | Can Rust reuse threading, BLAS, VML and VSL? | `_onedal_threader_*` entry points and a static deterministic reduction shim (ownership, callback lifetime, exception containment) that reproduces the legacy partition and join order bitwise; DAAL-free shims over the `service_*` layer for every service covariance uses (`xsyrk`, `xscal`, `vSub`, `vAdd`, `vInvSqrtI`, `xmeansOnePass`), MKL and reference variants, both BLAS integer widths; thread limits 1, N and nested; the shim allocates per-instance scratch, the kernel nothing; no extra allocations or copies, peak memory equal; large-index case | Needs a new runtime: stop |
| T4a Covariance batch | End to end, batch | Dense batch covariance through the public oneDAL API at S2, called from the oneDAL backend without `interop::call_daal_kernel`; DAAL class forwards to the same kernel, also for an input flagged `standardScoreNormalized`; no new `daal/` include; `x verify covariance`; both-mode tests; per-cell benchmark with fixed result options (cells of the reported classes reported, not gated: B6, D6); the five hyperparameters keep their effect, the block-size override checked on a shape that takes the batched branch; `csr_table` input through the new path, with a both-mode test; peak memory equal | Any gated cell regresses: fix or revert |
| T4b Covariance online | End to end, partial results | Online merge at S2; CPU partial states (count, sums, centered cross-product as the spec states them) interchange both ways between legacy and new kernels, through the oneDAL and DAAL public types, also from a DAAL input flagged `standardScoreNormalized`; `csr_table` input to `partial_compute` and host SPMD batch through the new path, with both-mode tests; Lean and TLA+ tier exercised once | Interchange fails: online stays legacy |
| T4c Control arm | Is Rust better than C++? | Same kernel, same C ABI, in modern C++; speed, size, build time, lines, defects found by gates and review. Result is provisional | feeds gate G |
| **Gate G** | Go or no-go on Linux x86-64 | Evidence against the thresholds frozen at T0. Rust must show the predeclared minimum benefit at no performance or size cost; **a tie favors C++** | No-go: C++ track only |
| T5 Deletion and zoning, Linux x86-64 | Does legacy shrink? | Callers mapped first (oneDAL PCA, both routes; DAAL PCA batch, online, distributed; EM's public parameter; CSR, distributed and other dense methods sharing the helpers); S4 compiles out only the dense `defaultDense` body, public DAAL classes and the exported kernel classes stay as adapters (full export list identical); S3 then S4 on Linux x86-64 only, other platforms keep the legacy kernel; ABI and consumer checks; retired implementations counted; every new path colored; zones switch to enforced mode | Cannot delete: stop |
| T6 Portability, per platform | Does it hold elsewhere? | For each runner in the matrix (Windows/MSVC, ARM, RISC-V, macOS; conda package; sklearnex subset without Rust installed): S2, S3, the same go rule, then S4 there. Cross-build without a runner is labelled compile-only and is not validation | Platform keeps the legacy fallback |

T2 and T3 run standalone with oneDAL's flags. From T1 on, Make and Bazel share sources and flags.
Every tracer ends with one results JSON, at most one ADR, a cross-vendor review, and no net growth
of `AGENTS.md`.

Covariance's only O(n p^2) step is MKL `xsyrk`, but its default mode also runs SIMD passes and VML
and VSL calls (B1), so T4 tests the T2 and T3 results on a real kernel, not plumbing only.
Reordered reductions are a numerical-contract choice, recorded in the spec.

## B5. After gate G

1. Architecture document written from the evidence: decisions plus proof.
2. Migrate by `slice-template.md`, in order of low DAAL coupling: PCA (covariance method); linear and ridge regression (primal/dual path of PR 3899); basic statistics (reuses PR 4015 models); k-means; trees and SVM last. Each slice walks S1 to S4 with spec, oracle, both-mode tests, benchmark, review, deletion, zone promotion.
3. No-regret C++ track: finish moving host services (BLAS, LAPACK, VML, RNG, memory) behind DAAL-free oneDAL-side headers, beyond what slices pulled in, and invert the DAAL-backed bodies behind the oneDAL-side threading, CPU-detection and memory headers. Lands as separate changes with an explicit rebaseline, so it does not distort slice measurements.

## B6. Open decisions (owner)

Raised by T1 (`dev/gates/results/T1.json`, ADR 0005, Proposed), open:

- E1, accept ADR 0005: A, as proposed; B, change a rule first. Recommended: A.
- E2, symbols of the static archive. A: `libonedal_core.a` gains exactly the declared `onedal_rs_*`
  functions, hidden, and one member; every shared export list stays identical (C8 reads "public
  symbols" as those lists). B: no new archive symbol, which needs each caller merged with the object
  (`ld -r`) once callers exist (T4a). Recommended: A.
- E3, panic handler. A: C `abort()` (SIGABRT, as an uncaught C++ exception; libc is already needed).
  B: a trap instruction (SIGILL; no import, one per architecture). Recommended: A.

Raised by T0 (`dev/gates/results/T0.json`): none open; D5 to D9 are decided below.

Owner item: open the upstream PR of branch `fix/dispatcher-cpu-extensions` (7d0de1b70). Once upstream
merges an equivalent fix, the pin moves past it and the deviation goes (`dev/gates/pin.toml`, `drop`).

D3, 2 Dec 2026: the dispatcher fix, a separate C++ change reviewed to AGREE on its own, is merged
unchanged (7d0de1b70, a deviation of `dev/gates/pin.toml` that `x check pin` verifies) and rebaselined
(`dev/gates/red-zone-changes.toml`). The host policy's CPU-extension limit now reaches the batch
covariance kernel through the universal-SPMD dispatcher (T0.md, Commands), so the sse2 and avx2 cells
left `[pending]` in `dev/gates/bench/covariance.toml`; their classes follow the D8 rule from an A/A
estimation run of those cells, fixed in the config before one confirming A/A run of the full grid.
D3 is closed: the confirming A/A run at a72cac5cf (`dev/gates/results/T0.json`, gate `bench`) reaches
+-1 % in all 42 gated cells and in 56 of the 98 reported ones. Seen there, not gated: single-threaded,
sse2 takes 1.9 to 3.3 times the avx512 time in medium, wide and nonbatched, but small.f32 runs in 28 us
with sse2 against 123 us with avx512 and 139 us with avx2 (for T2). Estimation at
ddcce1039 (gate `bench-estimate`): every cell's probe ran its ISA's kernel; 31 of the 80 cells are below
0.98, four in gated regimes (medium.f32.sse2.t8 0.0105, medium.f64.avx2.t8 0.85, nonbatched.f32.sse2.t8
0.9375, nonbatched.f64.sse2.t8 0.9795), so medium and nonbatched at 8 threads joined the 8-thread class
with their four avx512 cells: 42 of the 140 cells are gated (18 avx512, 12 sse2, 12 avx2; lowest chance
0.997), 22 of 60 before. Not taken: classes naming ISAs, which would keep those four avx512 cells gated;
a class is thread counts and shapes (`x check bench_config`), and changing that is the owner's call. A
cell's chance, as for D8: one `random.Random(1)` over the run's cells in name order; per cell, `pool` is
its `d` (pair order) then their negatives, and each of 2000 trials sorts 60 draws `rng.choice(pool)` and
passes when the 22nd and the 39th lie within ln(1 +- 0.01); the unrounded rate is compared with 0.98.

Decided on 1 Dec 2026:

- D9, gate G: gated cells decide. Gate G judges the gated cells only; reported cells are shown
  beside the decision with their numbers and pending cells are listed, and neither blocks it. The
  decision is as broad as the gated coverage and no evidence about the other cells. ADR 0013
  supersedes 0012 with this rule; thresholds unchanged.
- D8, more isolation first: benchmark windows may also move `system.slice`, `user.slice` and the
  other non-benchmark cgroups off socket 1 (runtime `AllowedCPUs`, as for Kubernetes), the benchmark
  running in its own unit on socket 1; the slow modes (tall at every thread count, small.f32.t1
  bimodal) are investigated; driver and protocol changes are allowed if applied by rule, never per
  cell. The new gating rule is fixed in the config before one confirming A/A run; classes still
  short stay reported, the lost coverage stated in T0.md. Applied: the window moves `system.slice`,
  `user.slice` and `init.scope` to socket 0 and `x bench` runs in `onedalbench.slice` (T0.md,
  Runners). Selection, once for D8: a class stays reported if one of its cells has a chance of +-1 % at
  60 pairs below 0.98 (symmetric bootstrap of the pairs of the A/A run at 3ac4d87d6,
  `git show 83ee9de46:dev/gates/results/T0.json`); every reported class has such a cell, every gated cell is at 0.98 or
  above (lowest 0.981), so the classes stay as they were. `x bench` applies the classes, not the
  criterion. Observed in diagnostic runs on the runner, raw logs there (`logs/tuning/exp-20261201`)
  and not in this repository, so unverified here: the isolation, DAAL thread pinning and huge pages
  narrowed no spread; small.f32.t1's two modes follow the stack's offset in its 4 KB page (ASLR off,
  the environment size alone sets +2 to +5 % at fixed offsets), so fixing the layout would bias A/B
  runs; multi-threaded calls fall on a few discrete levels (up to +50 % for tall at 8 threads) that
  track the call's L2 misses and page walks; tall at 1 thread varies per process with its LLC misses.
  Confirming A/A run at 8ed48b008 (`git show b9d3dd86c:dev/gates/results/T0.json`): all 22 gated cells within +-1 %, 20 of
  the 38 reported ones; gated coverage unchanged, 22 of the 60 measured cells.

Decided on 30 Nov 2026:

- D6, the A/A run short of +-1 % (at 7e743ffc1: 39 of 60 gated cells, 4 of 20 at 96 threads; in
  git history, `git show 2e49ae682:dev/gates/results/T0.json`): option B, then A. The benchmark
  window also turns automatic NUMA balancing off and moves the IRQs it can off socket 1 (the
  kernel keeps its managed ones), and DAAL's thread pinning in the driver is tried. Cells that still
  miss move into reported classes of `dev/gates/bench/covariance.toml`, a rule by thread count and
  shape fixed in the config before the confirming A/A run, which must then pass in every gated
  cell; the +-1 % target is unchanged. Accepted limit: S2 to S4 gate no regression in a reported
  class; gate G counted those cells (ADR 0012, rule 1) until D9. Not taken: C and D alone. Applied:
  pinning and huge pages helped some cells and hurt others, so neither is used; the classes are 96
  threads, tall, medium and wide at 32, tall and wide at 8, small and tall at 1 (commit 362d357fe
  gives the tuning runs); the A/A run at 3ac4d87d6 reaches +-1 % in all 22 gated cells and in 21 of
  the 38 reported ones (`git show 83ee9de46:dev/gates/results/T0.json`).
- D7, repetitions of S2 to S4: option A, `perf_repetitions = 60`, the A/A run's pairs too. Not
  taken: B, C.
- D5, `[gate_g]`: option B, frozen with S2 to S4 once `x bench` passes its gate (`budgets.toml`;
  S2 to S4 defer `accuracy_rel_tol` to T4a). Not taken: A.

Decided on 29 Nov 2026:

- D1, stage budgets and gate G thresholds: option B. `[stages.S1]` is frozen (size +0 %, the clean
  builds being bit-identical; clean build time +15 %); S2 to S4 stay proposed until the A/A run of
  `x bench` meets its precision on the tuned runner. Not taken: A, freeze all; C, other values.
- D2, host tuning: option B, then C for cells still short. Benchmark windows on `onedal-gnr` set
  the performance governor and a fixed uncore frequency on the benchmark socket, keep Kubernetes
  off it by cpuset and pause unattended upgrades, and restore all of it afterwards; `x bench`
  records the state in its host conditions. C: the warm-up of a run is 0.5 s and the A/A pairs
  are raised per thread count (`dev/gates/bench/covariance.toml`); the result is D6. Not taken: A,
  no tuning.
- D3, ISA dimension: option B, the dispatcher fix above. Until it lands the sse2 and avx2 cells
  are not measured and no part of T0's gate, which says so. Not taken: A, accept MKL-only ISA
  cells; C, a runner without AVX-512.
- D4 and go/no-go thresholds: ADR 0003, as drafted, and ADR 0004 are Accepted.
- C4 ([inventory](inventory/covariance.md), section 8), kernel scratch: option A, the oneDAL
  backend and the T3 reduce shim allocate and the kernel never does (B2, B3, T3). Not taken: B, an
  allocator callback (an ADR superseding ADR 0002's memory row), and C, one worst-case workspace
  (can exceed today's peak memory).
- C8, exported kernel classes: option A, thin adapters with the full export list identical (A3, B3,
  T0, T5, ADR 0004). Not taken: B, counting symbols as the ABI check does (revisit when the DAAL
  public API is retired), and C, stopping covariance at S3.
- Q2, `csr_table` input to dense covariance: in scope (B2, T4a, T4b, spec P14 and P15).
- Review rounds: no cap; a review ends only at AGREE (A3, ADR 0011).

---

## What I will do on approval

1. Replace `prompt-review-and-tracer-plan.md` with this plan.
2. Run Phase E, E1 to E8, in `C:\sources\oneDALRUST`, in bring-up mode: full AI, with a report to you after each step including any red-zone file changes.
3. Run the Phase E exit gate with a cold Claude agent and with Codex; fix and repeat until both pass.
4. Windows part of T0: covariance dependency and caller inventory (each DAAL header and symbol, file and line).
5. Stop before any build or benchmark: this machine has no `cargo`, `rustc` or `bazel`. Phase M needs named runners from you, at least one Linux host with icx, MKL, TBB, pinned Rust, and Lean/TLC.

Nothing is pushed or opened as a PR without you asking.

## Verification

- Each active check has a passing and a failing fixture.
- Cold-agent discoverability check passes with both vendors.
- `x zone` passes precedence fixtures and GitHub accepts `CODEOWNERS`.
- Review enforcement rejects stale, missing and same-vendor fixture records.
- Mapping table: every requirement of the original prompt maps to an invariant, a gate, an ADR or a "deferred" entry.
- Phase M: each tracer verifies itself through its gate and results JSON.

## Cross-vendor review of this plan

Reviewed with Codex CLI, model `us.openai.gpt-6.2-sol`, effort xhigh, read-only. Verdict on the
previous draft: not ready, 13 blocking findings, 8 gaps, 3 nits. All accepted and applied:

- Part A: staged check activation with fixtures; `CODEOWNERS` does not enforce, so enforcement runs from trusted base; review record outside the tree and bound to the diff; evidence links instead of test names; Miri scoped as optional nightly tool; ADRs keep stable paths.
- Part B: explicit stages S1 to S4 with rollback; go/no-go before deletion, thresholds predeclared; Make and Bazel aligned from T1; ABI must be identical, with consumer link-and-run; budgets instead of exact build time; predeclared performance margins; bitwise parity only where promised and non-rational references for eigensystems; panic policy; reduction shim; named ISA candidates; batch and online split with partial-state interchange; C++ relocation rebaselined.

Partly accepted: the reviewer called Part A over-engineered upfront. You asked for a strong
environment first, so Phase E stays, but the unsafe-count ratchet and zone-promotion automation are
deferred and checks activate only when their inputs exist.

Your decisions on the policy points the review raised:

- Deletion is per platform: Linux x86-64 first, other platforms keep the legacy fallback until validated.
- A tie between Rust and C++ favors C++.
- Phase E stays full; only the unsafe-count ratchet and zone-promotion automation are deferred.
- Red zone is not enforced during bring-up; AI runs fully and reports to you. Enforcement starts after a go.

Verified by me against the local checkout: `abi_check.sh` covers only `lib*.so` and ignores `abidiff`
status 4; `_daal_threader_reduce` takes a C++ `daal::Reducer&`. Not independently verified: the reviewer's claim about Rust 1.89 AVX-512 stabilization (T2 confirms).
