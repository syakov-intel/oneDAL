# Slice template

Copy for each algorithm after gate G ([charter.md](charter.md), "After gate G"): the kernel is Rust
after a go and C++ after a no-go. A slice walks S1 to S4 and is done only at S4. Replace `<algo>`
throughout.

## Before code

- Spec: `dev/formal/<algo>/spec.md` from `dev/formal/_template/spec.md`; every property linked
  or `pending <tracer>`; `x check spec_evidence` exits 0.
- Inventory: `dev/rust-migration/inventory/<algo>.md` with the sections T0 lists
  ([tracers/T0.md](tracers/T0.md)); contradictions with the plan are fixed in the docs or go to
  plan.md, B6, as owner decisions.
- DAAL debt (ADR 0004), recorded below: "shim" (a DAAL-only service the slice wraps), "body" (a
  oneDAL-side interface whose body calls DAAL), "interface" (a oneDAL-side header that includes
  DAAL). The kernel depends only on oneDAL-side interfaces.
- Reuse: every service the kernel uses, not only its hot loop, through shims (ADR 0002,
  `dev/gates/reuse-inventory.md`); a missing oneDAL-side shim is added by this slice.
- Reductions keep the legacy partition and join order, or the spec records the change.
- Memory: the kernel allocates nothing; the oneDAL backend allocates the fixed workspace it
  reports, a reduce shim the per-instance scratch (plan.md B2); peak memory stays equal.
- Inputs: every table kind the oneDAL API accepts today (covariance: `csr_table`) takes the new
  path, with a both-mode test where none exists.
- Known behaviours of the legacy path (such as repeated kernel runs) stay; a fix is a separate
  change with its own measured gate.
- Budgets: the slice uses the frozen `[stages.*]` of `dev/gates/budgets.toml`; a change is a
  red-zone change with a reason.

## Steps

| Step | Gate (exit 0) |
| --- | --- |
| S1: kernel behind the flag, flag off | `x build`, `x test`; symbols and ABI equal the baseline; prebuilt consumers link and run |
| Oracle and differential tests | `x verify <algo>`; also `--slow` when the spec, a model or the merge code changes |
| S2: both kernels linked, legacy default | ABI identical, no unexpected public symbols or dependencies; `x test` in both modes; `x bench` per gated cell within `[stages.S2]`; prebuilt consumers link and run |
| S3: new kernel default | as S2, within `[stages.S3]` |
| S4: legacy compiled out where S3 holds; DAAL classes and exported kernel classes stay as adapters | full export list and ABI identical; `x test`; prebuilt consumers link and run; `x bench` per gated cell within `[stages.S4]` on the release artifacts; retired implementations and call sites counted; DAAL-include count lower |
| Zone promotion | ADR plus a green `CODEOWNERS` line for the kernel directory (`rust/kernels/<algo>/` for Rust) if evidence is complete; `x check zones` |

Each step adds its entry to the one results file of the slice, `dev/gates/results/<algo>.json`, and
gets `x review` and `x review --enforce`.

## Record

| Item | Value |
| --- | --- |
| Algorithm | `<algo>` |
| Spec | `dev/formal/<algo>/spec.md` |
| Kernel | `rust/kernels/<algo>/` or the C++ arm |
| DAAL debt kept | shim: ; body: ; interface: |
| ADR (at most one) | |
| Results | `dev/gates/results/<algo>.json`, one entry per step |
| Platforms at S4 | Linux x86-64 first; others per T6 |
