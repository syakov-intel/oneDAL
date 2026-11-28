# 0001. Agentic-first process, budgets and cross-vendor review

Status: Accepted

## Context
The fork replaces DAAL CPU kernels over many increments, written mostly by AI agents from two
vendors. Prose rules rot and grow with every increment. A model reviewing its own output shares
its blind spots. The plan is `dev/rust-migration/plan.md` (Part A).

## Decision
- One home per kind of knowledge:
  - how to build, test, benchmark, verify, review: a verb of `dev/gates/x`; docs name the verb and CI runs the same verb;
  - a checkable rule: a module in `dev/gates/checks/` with pass and fail fixtures in `dev/gates/fixtures/`;
  - a decision that cannot be a check: an ADR in `docs/adr/`;
  - where to look: the router section of `AGENTS.md`, at most 150 lines in total;
  - what an algorithm must do: `dev/formal/<algo>/spec.md`;
  - evidence: one `dev/gates/results/*.json` per tracer or slice, with SHA and toolchain.
- Budgets and tolerances live in `dev/gates/budgets.toml`, one set per stage, frozen before measuring.
- Every gate is one `x` invocation with exit code 0 or 1 and one results JSON.
- Checks activate when their inputs exist; each tracer names the checks it adds.
- Every change is reviewed by a model from a vendor other than the author's before a human.
  `x review` writes a record bound to base SHA and diff hash, outside the reviewed tree;
  `x review --enforce`, run from the trusted base, rejects a missing, stale, same-vendor or
  unsettled record. Each finding is fixed or dismissed with a written reason.
- Zones and the bring-up mode follow ADR 0009.

## Evidence
- `x check` and `x check --fixtures` exit 0 at the end of Phase E (E1 to E8).
- Review enforcement: fixtures in `dev/gates/fixtures/review_record/` (stale, missing, same-vendor, unsettled).
- The plan was reviewed by Codex CLI (us.openai.gpt-6.2-sol, effort xhigh): 13 blocking findings, applied.
- Pending: the Phase E exit gate, a cold agent per vendor answering from `AGENTS.md` alone.

## Consequences
- A tracer that adds a rule adds a check; `AGENTS.md` has no net growth per tracer.
- Each change costs one reviewer run; the record is a CI artifact, not a file in the tree.
- Deferred until the first slice shows they pay off: a numeric unsafe-count ratchet and
  automation of zone promotion.

## Supersedes
None.
