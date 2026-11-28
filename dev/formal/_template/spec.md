# ALGO specification

Status: draft

Copy this directory to `dev/formal/<algo>/` and replace the placeholders. Optional subdirectories
follow the PR 4015 layout of `dev/formal/`: `lean/` (Lean 4 proofs of algebraic identities),
`tla/` (TLA+ models of protocols), `numeric/` (reference oracle and adversarial inputs).
`x check spec_evidence` validates this file; `x verify <algo>` runs its evidence.

## Scope

Pin, code paths covered (file and function), inputs, options and result fields; what is out of scope.

## Numerical contract

Where results are bitwise equal (same operation order, BLAS and ISA) and where a tolerance from
`dev/gates/budgets.toml` applies; reduction order; edge cases (empty, one row, constant column,
NaN and infinity).

## Properties

Number properties from 1 without gaps. Each has exactly these fields, one line each:

```text
### P1. <short title>
Statement: <what holds, precisely enough to test>
Assumptions: <inputs, arithmetic (reals or IEEE), bounds; Lean: what the proof assumes; TLA+: TLC bounds and model-to-code mapping>
Evidence: [<label>](<path relative to this file>), or: pending <tracer>: <what will provide it>
Run: `<command from the repository root>` (required when Evidence links a file)
Tier: fast | slow
```

- Evidence links runnable evidence (a test, a proof or a model run), not a test name.
- `Run` joins steps with `&&`. A step is `cd <dir>` or one of: `bazel test //<package>:<target>`
  (options `--config=`, `--test_output=`, `--device=`, `--verbose_failures`, `--nocache_test_results`),
  `pytest <path>` or `python -m pytest <path>` (`-q -v -x -s`), `python <script>` or
  `sh <script>` with the script under `dev/formal/`, `lake build` or `lake env lean <file>` in a
  Lake package. It must name each linked file or the Bazel package, Lake package or test
  directory holding it.
- Limit: `x check` checks the form only. It cannot prove that the command exercises the evidence
  (a target that does not build the linked file, a script that ignores it); running it in
  `x verify <algo>` and reviewing the evidence code are the proof.
- `pending` names a tracer from `dev/rust-migration/tracers/` and is allowed only while `Status: draft`.
- `fast` runs in `x verify <algo>` (spec, oracle, differential tests); `slow` only with `--slow`
  (Lean, TLA+), required when the spec, a model or the merge code changes.
- Lean proves the algebra over the reals under its assumptions; TLC checks the configured model;
  neither checks the native code.
