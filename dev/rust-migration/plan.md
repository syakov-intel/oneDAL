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
| 0003 Go/no-go thresholds for Rust versus C++ (predeclared) | T0 |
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
| Memory | `service_memory`, scalable allocation | Caller-owned buffers; kernels do not allocate |
| Helpers | sort, heap, hash table, finiteness check, pairwise distances (listed in the checkout's `AGENTS-reuse-section.md`) | Reuse when DAAL-free or cheap to free; otherwise port with the slice |
| Third-party crates | none | None by default; one needs an ADR |
| IPP | No routine use found; `daaldep.ipp` in the makefile is a leftover variable | Nothing to reuse; confirm at the pinned SHA |

Every backend has an MKL variant and a reference variant (OpenBLAS, OpenRNG) for ARM and RISC-V, so
shims wrap the `service_*` layer, never MKL directly. Invent only the kernel itself, and only with a spec.

**Interface direction (ADR 0004).** DAAL interfaces are to be retired in favour of oneDAL
interfaces, and this migration must make that easier, not harder.

- New kernels are reached from `oneapi/dal/algo/<algo>/backend/cpu/` directly, not through `interop::call_daal_kernel`. The kernel ABI takes plain buffers taken from `dal::table` and `dal::array`; no `NumericTable`.
- Services are taken from the oneDAL side where they exist: the exported `_onedal_threader_*` entry points (`oneapi/dal/detail/threading.hpp`), oneDAL CPU detection, oneDAL hyperparameters. The `_daal_*` and `daal::` equivalents are used only where no oneDAL one exists, and each such use is listed as debt.
- Where a host service exists only on the DAAL side (host BLAS, LAPACK, VML, RNG wrappers; `backend/primitives` is mostly GPU), the slice that needs it adds a DAAL-free C shim on the oneDAL side. This is the no-regret track, pulled in on demand.
- While the DAAL public API exists, the DAAL class is a thin adapter that forwards to the same kernel. Retiring DAAL later means deleting adapters, not kernels.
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
- Each finding is fixed or dismissed with a written reason. The enforcement check runs from the trusted base branch, not from PR code, and rejects a missing, stale or same-vendor record. Its rejection logic is tested with fixed recorded fixtures; a live seeded-defect run is a smoke test only, since model output is not deterministic.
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

- Covariance CPU path: `cpp/oneapi/dal/algo/covariance/backend/cpu/compute_kernel_dense.cpp` calls `daal::algorithms::covariance` through `interop::call_daal_kernel`. The DAAL kernel (`covariance_impl.i`) is `xsyrk` plus `PRAGMA_OMP_SIMD` reductions plus `static_threader_reduce` plus the `denseUpdateStepBlockSize` hyperparameter.
- Threading has C entry points on both sides: `_daal_threader_*` and exported `_onedal_threader_*` (`oneapi/dal/detail/threading.hpp`). The DAAL reduce path takes a C++ `Reducer&` and needs a shim.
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
- oneDAL interfaces first (A3, ADR 0004): kernels sit behind `oneapi::dal`, take plain buffers, and use oneDAL-side services. The DAAL public API stays for now as a thin adapter onto the same kernel.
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
| Accuracy | n/a | bitwise only where promised (same operation order, BLAS and ISA); otherwise stated tolerance against the reference oracle, with explicit edge cases | same |
| Performance | n/a | per cell (shape, threads, ISA, dtype); predeclared margin, repetitions, randomized pair order and confidence rule; an inconclusive cell is not a pass | same, on final release artifacts |
| Peak memory, allocations, copies | n/a | equal | equal or lower |
| Existing tests | pass | pass in both modes, Bazel CPU tests plus smoke test of Make-built static and shared packages | pass |
| Legacy | n/a | no new `daal/` include | retired implementations and call sites counted; DAAL-include count lower |

Budgets are frozen per stage in `budgets.toml` before measuring. The A/A run only shows the harness
reaches the required precision; it does not set the acceptable slowdown. Every gate is one `x`
invocation with exit code 0 or 1 and one results JSON.

## B4. Tracer ladder (each adds one risk; time box about 1 to 2 days)

| Tracer | Question | Automatic gate | Kill or branch |
|---|---|---|---|
| T0 Baseline, no Rust | Can we measure? | Pinned SHA builds in Make and Bazel; symbols, ABI, size, build time, peak memory, covariance and PCA tests recorded; harness reaches the predeclared precision; go/no-go thresholds and stage budgets frozen; runner matrix named | Harness cannot reach precision: fix first |
| T1 Link | Can a Rust staticlib live inside `libonedal_core`? | S1 equals baseline; flag on: no unexpected public symbols or dependencies, no unwinding across ABI, static and shared link, size within budget; same source list and flags in Make and Bazel | Cannot hide the runtime: stop |
| T2 ISA probe | Which specialization strategy? | Non-BLAS loop (column sums, sums of squares, min/max); candidates: per-ISA recompilation, function-level `target_feature` with runtime dispatch, explicit `core::arch` intrinsics; SSE2/AVX2/AVX-512 by f32/f64; intrinsics compile-probed at the pinned Rust; reachable baseline code audited; run on real or VM-limited feature tiers; strict-order and explicit-SIMD variants measured separately against the icx C++ loop | Rust cannot match on stable: SIMD kernels stay C++ |
| T3 Services | Can Rust reuse threading and BLAS? | `_onedal_threader_*` entry points and a reduction shim (ownership, callback lifetime, exception containment); `xsyrk` through a DAAL-free shim over the `service_*` layer, MKL and OpenBLAS variants, both BLAS integer widths; thread limits 1, N and nested; no extra allocations or copies; large-index case | Needs a new runtime: stop |
| T4a Covariance batch | End to end, batch | Dense batch covariance through the public oneDAL API at S2, called from the oneDAL backend without `interop::call_daal_kernel`; DAAL class forwards to the same kernel; no new `daal/` include; `x verify covariance`; both-mode tests; per-cell benchmark; block-size override honored; peak memory equal | Any cell regresses: fix or revert |
| T4b Covariance online | End to end, partial results | Online merge at S2; legacy and Rust partial states interchange both ways; Lean and TLA+ tier exercised once | Interchange fails: online stays legacy |
| T4c Control arm | Is Rust better than C++? | Same kernel, same C ABI, in modern C++; speed, size, build time, lines, defects found by gates and review. Result is provisional | feeds gate G |
| **Gate G** | Go or no-go on Linux x86-64 | Evidence against the thresholds frozen at T0. Rust must show the predeclared minimum benefit at no performance or size cost; **a tie favors C++** | No-go: C++ track only |
| T5 Deletion and zoning, Linux x86-64 | Does legacy shrink? | Callers mapped first (PCA, CSR, distributed); S3 then S4 on Linux x86-64 only, other platforms keep the legacy kernel; ABI and consumer checks; retired implementations counted; every new path colored; zones switch to enforced mode | Cannot delete: stop |
| T6 Portability, per platform | Does it hold elsewhere? | For each runner in the matrix (Windows/MSVC, ARM, RISC-V, macOS; conda package; sklearnex subset without Rust installed): S2, S3, the same go rule, then S4 there. Cross-build without a runner is labelled compile-only and is not validation | Platform keeps the legacy fallback |

T2 and T3 run standalone with oneDAL's flags. From T1 on, Make and Bazel share sources and flags.
Every tracer ends with one results JSON, at most one ADR, a cross-vendor review, and no net growth
of `AGENTS.md`.

Covariance's hot loop is MKL `xsyrk`, so T4 tests plumbing, not Rust SIMD; the T2 probe tests SIMD.
Reordered reductions are a numerical-contract choice, recorded in the spec.

## B5. After gate G

1. Architecture document written from the evidence: decisions plus proof.
2. Migrate by `slice-template.md`, in order of low DAAL coupling: PCA (covariance method); linear and ridge regression (primal/dual path of PR 3899); basic statistics (reuses PR 4015 models); k-means; trees and SVM last. Each slice walks S1 to S4 with spec, oracle, both-mode tests, benchmark, review, deletion, zone promotion.
3. No-regret C++ track: finish moving host services (BLAS, LAPACK, VML, RNG, memory) behind DAAL-free oneDAL-side headers, beyond what slices pulled in. Lands as separate changes with an explicit rebaseline, so it does not distort slice measurements.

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
