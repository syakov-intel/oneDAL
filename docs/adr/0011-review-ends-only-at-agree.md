# 0011. Agentic-first process, budgets and cross-vendor review that ends only at AGREE

Status: Proposed

## Context
ADR 0010 let a written dismissal settle a CHANGES REQUIRED record (`x review --dismiss`), so the
owner's decision that rounds have no cap and a review ends only at AGREE (plan.md B6, 29 Nov 2026)
held by convention, not by the gate. 0010 is accepted and immutable, so this ADR restates it with
that rule; everything else in 0010 is unchanged.

## Decision
- One home per kind of knowledge:
  - how to build, test, benchmark, verify, review: a verb of `dev/gates/x`; docs name the verb and CI runs the same verb;
  - a checkable rule: a module in `dev/gates/checks/` with pass and fail fixtures in `dev/gates/fixtures/`;
  - a decision that cannot be a check: an ADR in `docs/adr/`;
  - where to look: the router section of `AGENTS.md`, at most 150 lines in total;
  - what an algorithm must do: `dev/formal/<algo>/spec.md`;
  - evidence: one `dev/gates/results/*.json` per tracer or slice, with SHA and toolchain.
- Budgets and tolerances live in `dev/gates/budgets.toml` and `dev/gates/tolerances/`, one set per stage, frozen before measuring.
- Every gate is one `x` invocation with exit code 0 or 1 and one results JSON.
- Checks activate when their inputs exist; each tracer names the checks it adds.
- Every change is reviewed by a model from a vendor other than the author's before a human.
  `x review` writes a record bound to base SHA and diff hash, outside the reviewed tree;
  `x review --enforce`, run from the trusted base, rejects a missing, stale, same-vendor or
  unsettled record.
- Rounds have no cap. Only an AGREE verdict for the final diff settles a review: a full round, or the
  last of verification rounds chained back to one. Each finding is fixed, or rebutted in the fix
  commit message; the next verification round accepts the rebuttal or insists. Nothing else settles a
  finding: `x review` has no `--dismiss`, and a `dismissal` in a record settles nothing and closes no
  finding. The field stays in the record format, so changing it after a later round was shown the
  record still breaks that round's chain.
- A local `x review` (`dev/gates/review.toml`) confines the reviewer as ADR 0010 found, and no further:
  only the `env_pass` variables; a prompt that forbids edits, running code of the change and reads
  outside the repository; no record if the work tree or HEAD changed. Codex CLI, `-s read-only`: its
  commands cannot write or use the network, but can read every file the user can, run code of the
  change and see the credentials in their environment. Claude CLI: only Read, Grep and Glob, which
  `--restricted` confines to the working directory (settings files ignored); `--strict-mcp-config`
  loads no MCP server; `dontAsk` denies the rest; untracked, ignored and `.git/` files stay readable.
- Deferred: the isolated CI job plan A3 needs, as ADR 0010 states it. Until it exists, a local review
  meets neither the public-files-only limit nor credential isolation.
- Zones and the bring-up mode follow ADR 0009.

## Evidence
- `dev/gates/fixtures/review_record/`: `x review --enforce` rejects `fail_dismissal_settles_nothing`,
  `fail_dismissed_verification` and `fail_dismissed_beside_agree`, which it accepts with the 0010 rule
  restored; the rebuttal cases (`pass_rebuttal_round`, `pass_chain_after_rebuttal`, ...) still pass.
- The recorded review of base 80f749ce4 used no dismissal and ended in AGREE at bd863daa9;
  `x review --enforce --base 80f749ce4 --head bd863daa9` still exits 0.
- Evidence for the confinement and the pending items: ADR 0010.

## Consequences
- A reviewer that insists on a finding the author holds wrong keeps the review open; the way out is
  a better rebuttal, a fix, or a new ADR from the owner.
- An enforcer older than this ADR (run from an older base) still honors dismissals; the rule binds
  from the first base that contains it.
- Each round costs one reviewer run; the record lives outside the tree. Deferred until the first
  slice shows they pay off: a numeric unsafe-count ratchet and automation of zone promotion.

## Supersedes
0010
