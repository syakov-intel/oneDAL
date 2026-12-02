# Architecture decision records

One decision per file, `NNNN-kebab-title.md`, at most 60 lines. The path never changes.

## When to write one

Only when a decision constrains future work and cannot be a check in `x check`. At most one per tracer or slice. An accepted ADR is never edited, moved or deleted: a new ADR supersedes it, and the index below shows `Superseded by NNNN`. A proposed ADR may still change.

## Template

```markdown
# NNNN. Title

Status: Proposed | Accepted | Deprecated

## Context
What forces the decision; facts with their source.

## Decision
What is decided, as rules a later change can be checked against.

## Evidence
Links to runs, results JSON, checks or reviews that support it; what is still to confirm.

## Consequences
What gets easier, what gets harder, what is deferred.

## Supersedes
None, or the numbers of the ADRs this one replaces.
```

`x check adr_index` checks the name, the first heading, the status line, the five sections, this index, and that accepted ADRs are unchanged since the base.

## Index

<!-- index:start -->
| ADR | Title | Status |
| --- | --- | --- |
| [0001](0001-agentic-first-process.md) | Agentic-first process, budgets and cross-vendor review | Superseded by 0010 |
| [0002](0002-reuse-versus-invent.md) | Reuse versus invent | Accepted |
| [0003](0003-go-no-go-thresholds-rust-versus-cpp.md) | Go/no-go thresholds for Rust versus C++ | Superseded by 0012 |
| [0004](0004-onedal-interfaces-first.md) | oneDAL interfaces first, DAAL as a thin adapter | Accepted |
| [0005](0005-rust-runtime-panic-and-link-model.md) | Rust runtime, panic policy and link model | Proposed |
| [0009](0009-color-zones.md) | Color zones, promotion rule and enforced mode | Proposed |
| [0010](0010-agentic-first-process-and-confined-review.md) | Agentic-first process, budgets and confined cross-vendor review | Superseded by 0011 |
| [0011](0011-review-ends-only-at-agree.md) | Agentic-first process, budgets and cross-vendor review that ends only at AGREE | Accepted |
| [0012](0012-go-no-go-thresholds-at-60-pairs.md) | Go/no-go thresholds for Rust versus C++, at 60 pairs per cell | Superseded by 0013 |
| [0013](0013-go-no-go-judged-on-gated-cells.md) | Go/no-go for Rust versus C++, judged on gated cells | Accepted |
<!-- index:end -->

Planned, written by their tracer (`dev/rust-migration/charter.md`): 0006 ISA specialization strategy (T2); 0007 threading, reduction and BLAS through a C shim (T3); 0008 go/no-go per platform (gate G, then T6). 0009 is final at T5.
