# Slice template

Copy for each algorithm after gate G ([charter.md](charter.md), "After gate G"): the kernel is Rust
after a go and C++ after a no-go. A slice walks S1 to S4 and is done only at S4. Replace `<algo>`
throughout.

## Before code

- Spec: `dev/formal/<algo>/spec.md` from `dev/formal/_template/spec.md`; every property linked
  or `pending <tracer>`; `x check spec_evidence` exits 0.
- Callers and DAAL coupling: each DAAL header and symbol the algorithm uses, with file and line;
  each `_daal_*` or `daal::` service the slice keeps is listed here as debt (ADR 0004).
- Reuse: services from `dev/gates/reuse-inventory.md` through shims (ADR 0002); a missing
  oneDAL-side shim is added by this slice.
- Budgets: the slice uses the frozen `[stages.*]` of `dev/gates/budgets.toml`; a change is a
  red-zone change with a reason.

## Steps

| Step | Gate (exit 0) |
| --- | --- |
| S1: kernel behind the flag, flag off | `x build`, `x test`; symbols and ABI equal the baseline; prebuilt consumers link and run |
| Oracle and differential tests | `x verify <algo>`; also `--slow` when the spec, a model or the merge code changes |
| S2: both kernels linked, legacy default | ABI identical, no unexpected public symbols or dependencies; `x test` in both modes; `x bench` per cell within `[stages.S2]`; prebuilt consumers link and run |
| S3: new kernel default | as S2, within `[stages.S3]` |
| S4: legacy compiled out where S3 holds | ABI identical; `x test`; prebuilt consumers link and run; `x bench` per cell within `[stages.S4]` on the release artifacts; retired implementations and call sites counted; DAAL-include count lower |
| Zone promotion | ADR plus a green `CODEOWNERS` line for the kernel directory (`rust/kernels/<algo>/` for Rust) if evidence is complete; `x check zones` |

Each step adds its entry to the one results file of the slice, `dev/gates/results/<algo>.json`, and
gets `x review` and `x review --enforce`.

## Record

| Item | Value |
| --- | --- |
| Algorithm | `<algo>` |
| Spec | `dev/formal/<algo>/spec.md` |
| Kernel | `rust/kernels/<algo>/` or the C++ arm |
| DAAL debt kept | |
| ADR (at most one) | |
| Results | `dev/gates/results/<algo>.json`, one entry per step |
| Platforms at S4 | Linux x86-64 first; others per T6 |
