# Requirement mapping

Every requirement of [plan.md](plan.md) maps to an invariant (stated where agents read it), a gate
(a check or an `x` verb with exit 0 or 1), an ADR, or a deferred entry with the tracer that owns it.

| Plan | Requirement | Kind | Where |
| --- | --- | --- | --- |
| A1 | One home per kind of knowledge; docs name verbs | ADR, gate | ADR 0011; `x check router`, `x check links` |
| A1 | `AGENTS.md` is a router within 150 lines | gate | `x check doc_budgets`, `x check router` |
| A1 | ADR: one decision per file, 60 lines, stable path, index with status and supersession | gate | `x check adr_index`, `x check doc_budgets` |
| A1 | One `spec.md` per algorithm | gate | `x check spec_evidence`; `dev/formal/_template/spec.md` |
| A1 | Evidence: one results JSON per tracer or slice, with SHA and toolchain | invariant, gate | charter; `x check results`; `dev/gates/results/T0.json` |
| A2 | Layout: `rust/kernels`, `rust/ffi`, `rust/isa`, `docs/adr`, `dev/formal/<algo>`, `dev/gates` | invariant | `rust/AGENTS.md`, `AGENTS.md`; `rust/ffi` created by T1, `rust/isa` by T2, `rust/kernels` by T4a |
| A2 | `x` verbs build, test, bench, verify, check, zone, review | gate | `python dev/gates/x --help`; `x check router` |
| A3 | ADR template, when-to-write rule, immutability of accepted ADRs | gate | `docs/adr/README.md`; `x check adr_index` (base comparison) |
| A3 | At most one ADR per tracer or slice | invariant | charter, slice template; review |
| A3 | ADRs 0001, 0002, 0004 at E4; 0009 drafted at E6; 0010 supersedes 0001; 0011 supersedes 0010 | ADR | `docs/adr/` |
| A3 | ADR 0013 (Accepted, supersedes 0012, which superseded 0003 at T0); 0005 (Proposed at T1); 0006, 0007, 0008; 0009 final | ADR; deferred | `docs/adr/`; T2, T3, G and T6, T5 |
| A3 | Reuse versus invent, from an inventory regenerated at the pin | ADR, gate | ADR 0002; `x check inventory`; `dev/gates/tools/reuse_inventory.py` |
| A3 | IPP use confirmed at the pin | gate | `dev/gates/reuse-inventory.md` (IPP section), `x check inventory` |
| A3 | Shims wrap `service_*`, MKL and reference variants | invariant, gate | ADR 0002; T3 gate (MKL and OpenBLAS) |
| A3 | Kernels called from `backend/cpu`, plain buffers, no `NumericTable` | ADR, gate | ADR 0004; T4a gate |
| A3 | Kernels depend only on oneDAL-side interfaces; DAAL-backed bodies and DAAL interfaces listed as debt (shim, body, interface) | ADR | ADR 0004; slice template record; inventory section 3 |
| A3 | DAAL class is a thin adapter onto the same kernel | ADR, gate | ADR 0004; T4a gate |
| A3 | No new `daal/` include; DAAL-include count only falls | gate | `x check daal_includes`; `budgets.toml` `[legacy]` (102 at the pin) |
| A3 | Correctness tiers: spec, oracle, Lean, TLA+, evidence check | gate | `x verify <algo>` (`--slow` for Lean and TLA+); `x check spec_evidence` (links and runner forms only; running the command is the proof) |
| A3 | Spec evidence check tested on fixtures | gate | `dev/gates/fixtures/spec_evidence/` |
| A3 | Oracle: exact rationals or high precision with residual checks; adversarial inputs; differential test | deferred | covariance spec P7, P10 (T4a, T4b); slice template |
| A3 | Lean only for algebra, TLA+ only for protocols, assumptions and TLC bounds recorded | invariant | spec template |
| A3 | Sanitizer and stress tests at the boundary; Miri optional on FFI-free kernels | invariant; deferred | `rust/AGENTS.md`; T3 gate |
| A3 | Cross-vendor review before a human, with charter, ADRs and spec as context | gate | `x review` runs Codex CLI or Claude CLI read-only; `dev/gates/review.toml` |
| A3 | Record outside the tree, bound to base SHA and diff hash, void when the diff changes | gate | `x review --enforce`; fixtures stale and missing |
| A3 | Enforcement rejects missing, stale and same-vendor records; each finding fixed or rebutted, and only AGREE settles (no dismissal) | gate | ADR 0011; `dev/gates/fixtures/review_record/` (`*dismiss*` cases) |
| A3 | Rounds without a cap until AGREE and an accepted record at the final HEAD; fix-only diffs re-reviewed by verification rounds chained back to a full round, a broken chain rejected | invariant, gate | `dev/gates/README.md`; `x review --fixes-since`; `review_record` cases `*verification*`, `*chain*`, `*rebuttal*`, `*rerun*` |
| A3 | Enforcement in CI from the trusted base; record published as CI artifact and PR comment; reviewer credentials isolated | deferred | isolated CI review job (ADR 0011); needs CI in the fork |
| A3 | Outbound context limited to the diff and public files | invariant (partial); deferred | local review: prompt, Codex read-only sandbox, Claude `--restricted`, as ADR 0011 lists (reads are not limited to public files); full limit: the isolated CI job (ADR 0011) |
| A3 | Models disclosed in the PR description | invariant | `AGENTS.md` "Rust backend" |
| A3 | Zone definitions (PR 3938) and matching | ADR, gate | ADR 0009; `x zone`; `x check zones` |
| A3 | Zone table for new paths | gate | `.github/CODEOWNERS`; `budgets.toml` `[zones.expect]`; `x check zones` |
| A3 | No unowned new paths | gate | `x check codeowners` |
| A3 | Last-match precedence tested | gate | `dev/gates/fixtures/zones/cases.toml`, case `fail_precedence` |
| A3 | GitHub accepts `CODEOWNERS` | gate; deferred | `x zone --github OWNER/REPO@REF`; needs a pushed branch of the fork |
| A3 | Bring-up mode: red changes reported with old value, new value, reason | gate | `x zone --report`; `x check red_zone_report` (old and new sha256; a reason with `since` covers only the latest transition, earlier ones in the ledger's history) |
| A3 | Enforced mode is one setting, after a go | gate; deferred | `budgets.toml` `mode`; `x check budgets`; T5 |
| A3 | New code yellow; promotion to green per algorithm by ADR and `CODEOWNERS` line | ADR | ADR 0009; slice template |
| A3 | Checks activate when their inputs exist | invariant | tracer files, "Checks activated" |
| A3 | Unsafe-count ratchet; zone-promotion automation | deferred | after the first slice (ADR 0011) |
| A4 | E1 pin, merge SHAs, ancestry or patch equivalence | gate | `dev/gates/pin.toml`; `x check pin` |
| A4 | Phase E exit gate: cold agent per vendor | deferred | `dev/rust-migration/phase-e-exit.md`; run after Phase E review |
| B1 | Verified facts; T2 confirmations | invariant | charter "Facts at the pin"; T2 "Confirm"; `dev/rust-migration/inventory/covariance.md` (doc budget) |
| B1 | Inventory contradictions C1 to C9 reflected; owner decisions C4, C8 and Q2 recorded | invariant; deferred | plan.md B1 to B4, B6; tracers T0 to T5; spec |
| B2 | Stable Rust, no runtime, no new BLAS, C ABI, no `target-cpu=native`, no Rust needed by consumers | invariant, gate | `rust/AGENTS.md`; ADR 0005; `x check rust_args`, `link`; `x build --rust`, `x test --rust` (T1); T6 gates |
| B2 | Tracer Rust: `no_std`, no crates, caller-owned buffers, `panic=abort`, no unwinding | invariant, gate | `rust/AGENTS.md`; ADR 0005; `x check rust_deps`, `rust_args`, `rust_unsafe`, `link`; caller-owned buffers: T3, T4a |
| B2 | oneDAL interfaces first; legacy definition | ADR, invariant | ADR 0004; charter "Scope" |
| B2 | Kernels do not allocate: the backend allocates the fixed workspace, the reduce shim the per-instance scratch; peak memory equal (C4) | ADR, invariant; deferred | ADR 0002; plan.md B2; `rust/AGENTS.md`; T3 gate; ADR 0007 (T3) |
| B2 | `csr_table` input to dense covariance through the new path, with a test | deferred | spec P14, P15; T4a, T4b gates |
| B2 | Stages S1 to S4 with rollback; done only at S4; deletion per platform | invariant, gate | charter "Stages"; slice template; T5, T6 |
| B3 | Acceptance criteria per stage | gate | charter table; `[stages.*]` in `budgets.toml`; T0 checks |
| B3 | Public symbols: the full export list, exported kernel classes kept as adapters (C8) | ADR, gate | ADR 0004; `dev/gates/baselines/T0.json`; `x build` and `x check identity`, `baseline`; T5 gate |
| B3 | Budgets frozen per stage before measuring; A/A shows precision only | gate | `x check budgets` (`status`: S1 to S4 frozen); `x bench`, `x check bench_stats`, `bench_config` |
| B3 | Every gate is one `x` invocation, exit 0 or 1, one results JSON | invariant | ADR 0011; charter |
| B4 | Tracer ladder with questions, gates and kill criteria | gate | `dev/rust-migration/tracers/` |
| B4 | T2 and T3 standalone; Make and Bazel share sources and flags from T1 | invariant, gate | `rust/ffi/rustc.args`; `x build --rust` (Make's and Bazel's objects bit-identical); T2, T3 |
| B4 | Each tracer: results JSON, at most one ADR, review, no net growth of `AGENTS.md` | invariant | charter "How to work" |
| B4 | Rust versus C++ decided by evidence on the gated cells; a tie favors C++ | gate, ADR | T4c, gate G; `x check gate_g` (reported and pending cells as notes); `[gate_g]` (frozen); ADR 0013, 0008 |
| B4 | Reordered reductions recorded in the spec | invariant | spec template; `rust/AGENTS.md` |
| B4 | Reduce shim keeps the legacy partition and join order | deferred | T3 gate; covariance spec P13 |
| B4 | Shims for every service the kernel uses; known legacy behaviours fixed only as a separate gated change | invariant; deferred | plan.md B2; T3, T4a; slice template |
| B5 | Architecture document, slice order, no-regret C++ track with rebaseline | invariant | charter "After gate G"; slice template |
| Plan | Phase M runners named; nothing pushed without asking | invariant | T0 "Runners"; charter "Runners", "How to work" |
