# 0010. Agentic-first process, budgets and confined cross-vendor review

Status: Accepted

## Context
ADR 0001 set the process. Review round 5 of Phase E found that a local `x review` does not meet
plan A3's limits (outbound context is the diff and public repository files; reviewer credentials
are isolated from PR code): the reviewer CLI can read more than that. 0001 is accepted and
immutable, so this ADR restates it and records what a local review confines and what is deferred.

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
  unsettled record. Each finding is fixed or dismissed with a written reason.
- A local `x review` (`dev/gates/review.toml`) confines the reviewer as follows, and no further:
  - both: only the `env_pass` variables; the prompt forbids edits, running code of the change and
    reads outside the repository; no record is written if the work tree or HEAD changed;
  - Codex CLI, `-s read-only`: its commands cannot write or use the network, but can read every
    file the user can, run code of the change and see the credentials in their environment;
  - Claude CLI: only Read, Grep and Glob (no shell, no web); `--restricted` confines them to the
    working directory and ignores settings files, `--strict-mcp-config` loads no MCP server,
    `dontAsk` denies the rest. Untracked, ignored and `.git/` files in the work tree stay readable.
- Deferred: the isolated CI job A3 needs. It runs `x review` and `x review --enforce` from a
  checkout of the trusted base, holds only public files and the reviewer credentials, runs no code
  of the change, and publishes the record as CI artifact and PR comment. Until it exists, a local
  review meets neither the public-files-only limit nor credential isolation.
- Zones and the bring-up mode follow ADR 0009.

## Evidence
- `x check` and `x check --fixtures` exit 0 at the end of Phase E (E1 to E8).
- Review enforcement: fixtures in `dev/gates/fixtures/review_record/` (stale, missing, same-vendor, unsettled).
- The plan and Phase E were reviewed by Codex CLI (us.openai.gpt-6.2-sol, effort xhigh).
- Codex 0.169 on Windows, `-s read-only`: a command read a file outside the repository; a write there was denied.
- Claude 2.1.332 accepts `--restricted` and `--strict-mcp-config` (`claude --help` states the confinement above).
- Pending: network denial for Codex, a live Claude review with this launch, the Phase E exit gate.

## Consequences
- A tracer that adds a rule adds a check; `AGENTS.md` has no net growth per tracer.
- Each change costs one reviewer run; the record lives outside the tree.
- Until the CI job exists, review only public changes, from a checkout that holds no other secrets.
- Deferred until the first slice shows they pay off: a numeric unsafe-count ratchet and
  automation of zone promotion.

## Supersedes
0001
