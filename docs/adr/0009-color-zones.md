# 0009. Color zones, promotion rule and enforced mode

Status: Proposed

## Context
PR 3938 (open, applied at E1) gives each `.github/CODEOWNERS` rule a trailing `#blue`, `#green`,
`#yellow` or `#red` and adds `.github/workflows/inform_ai_level.yaml`, which reports the highest
color a PR touches. Blue: AI with minimal oversight. Green: AI with added testing. Yellow: AI with
manual verification by the submitter. Red: AI not allowed. `CODEOWNERS` only requests reviews; it
enforces nothing. Phase E through gate G is experimental work run fully by AI.

## Decision
- The zone of a file is the color of the last matching `CODEOWNERS` rule, matched rule by rule
  with `git check-ignore` as in PR 3938; a file no rule matches is yellow. `x zone <paths>` reports it.
- New paths are zoned in the `Rust backend and agentic environment` block of `CODEOWNERS`:
  `rust/`, `dev/gates/`, `AGENTS.md`, `CLAUDE.md`, `docs/adr/`, `dev/formal/` yellow;
  `dev/formal/**/{lean,tla,numeric}/` green; `dev/gates/budgets.toml`, `dev/gates/baselines/`,
  `dev/gates/tolerances/` and `.github/CODEOWNERS` red, also listed in `budgets.toml` `zones.red`.
  Owners of new lines have write access in the fork.
- New code defaults to yellow. `rust/kernels/<algo>/` is promoted to green per algorithm, by an ADR
  and a `CODEOWNERS` line, once its spec evidence is complete. Zoning of all new paths is complete at T5.
- Bring-up mode (`mode = "bring-up"` in `dev/gates/budgets.toml`): AI may change every zone,
  including red; nothing is blocked. Each change to a would-be-red file needs a reason in
  `dev/gates/red-zone-changes.toml` bound to the file's old and new sha256; `x zone --report`
  lists path, both hashes, old value, new value and reason. With `since`, the `new` of an entry
  that held in a ledger committed after the base, the reason covers only since -> new; earlier
  reasons stay in the ledger's git history, so a reason does not grow with each change.
- Enforced mode (`mode = "enforced"`, after a go at gate G): a named human lands red files;
  enforcement is `x zone` run in CI from the trusted base, not from PR code.

## Evidence
- Matching equals the PR 3938 shell logic on the same paths; `x zone` runs each rule in an empty
  repository, so the checkout's `.gitignore` cannot match for a rule (the workflow can).
- Precedence: `dev/gates/fixtures/zones/` (last match wins); samples of the zone table in
  `budgets.toml` `[zones.expect]`, checked by `x check zones`.
- GitHub accepts the trailing color: `x zone --github icfaust/oneDAL@dev/ai_awareness_in_review`
  reports only unknown upstream owners (69, inherited in a fork), no syntax error.
- Pending: the same query on a pushed branch of the fork.

## Consequences
- Loosened gates stay visible during bring-up through the report.
- Switching to enforced mode is one setting; this ADR becomes Accepted at T5.
- Automation of zone promotion is deferred.

## Supersedes
None.
