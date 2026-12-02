# dev/gates

Run `python dev/gates/x <verb>` from the repository root (Python 3.11+, standard library only); `x --help` lists the verbs, `x check --list` the checks.

## Adding a check

A check is `checks/<name>.py`, found by name:

- The first docstring line says what it enforces and since which step.
- `run(ctx)` returns one message per violation; an empty list means the rule holds. An optional
  `notes(ctx)` returns lines `x check` prints under the verdict, never a failure; each line of a fixture case's `notes` must appear in them.
- `ctx` (`Ctx` in `xlib/core.py`) is the repository or a fixture case. Read files and changes
  through it (`files`, `text`, `toml`, `changes`, `base_text`); git-reading checks use `ctx.repo`.
- `TREE_CHECK = False` keeps it out of `x check`; `RUNS_IN` names where it runs (`x check --list`).

## Fixtures

`fixtures/<name>/cases.toml` holds every case of check `<name>`. `x check --fixtures` writes
each case to a scratch directory and runs the check on it. A check has at least one `pass*` case,
which must report nothing, and one `fail*` case, each of whose `expect` lines must appear in a message.

```toml
[common]                                   # every case starts from this
changes = ["M dev/gates/budgets.toml"]     # ctx.changes(): A, M or D and a path
[common.files]
"tree/dev/gates/budgets.toml" = '''...'''  # the checked tree
"base/dev/gates/budgets.toml" = '''...'''  # the base commit (ctx.base_text)

[case.pass]

[case.fail_stale]
expect = ["dev/gates/budgets.toml: stale"]
[case.fail_stale.files]
"tree/dev/gates/budgets.toml" = '''...'''  # replaces the common file
"base/dev/gates/budgets.toml" = false      # drops it
```

Files under `git/` are committed to a throwaway repository (`ctx.repo`); `unmerged/` adds a commit on a branch never merged,
`merge/side/` and `merge/main/` a side-branch and a main-line commit merged with `-s ours`, then `work/` files change the work tree.
`modes.txt` lines `base|tree|work <git mode> <path>` set file modes (default 100644; `tree` is the index,
`work` the work tree, default `tree`; `git|unmerged|side|main` that fixture commit's entry, 120000 a symlink), and `config core.fileMode false` turns mode tracking off.
`history.txt` lines `<git mode> <blob> <path>` are a path's entries in commits after the pin (`pin`).
`ledger-history/<n>/` is the tree of a commit after the base that changed the red-zone ledger
(`red_zone_report`). Other files (`records/`, `commits/`, `*.toml`, `*.txt`, `*.json`) are read by their check.

## Review

- `--base` is the commit the change starts from: where the branch left its target
  (`git merge-base HEAD <target>`), or the last commit an earlier change's review settled. The
  default, the pin, also covers every earlier change. All rounds of one change use the same base.
- Rounds have no cap and only AGREE ends a review (ADR 0011): `x review --enforce --base B` exits 0
  at the final HEAD only after a round returned AGREE for its diff. The first round is full,
  `x review --base B`. Commit a fix for each valid finding and a rebuttal of each wrong one in the
  message (an empty commit if nothing is fixed); then `x review --base B --fixes-since H` (H: the
  head the last round reviewed) is a verification round: it gets `git diff H HEAD`, the outputs of
  the rounds of `git diff B H` with findings and the messages, and accepts each rebuttal or insists.
- Every record is kept, so a rerun hides no findings. `--enforce` follows the chain back to a full
  record of B and refuses a gap, a changed `git diff`, a round not shown the records before it or not
  in the history (its head), open findings no round was shown, and a round verified for two diffs
  (enforced mode: base config throughout). A full round at a new HEAD starts a new chain.
