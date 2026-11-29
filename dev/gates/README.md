# dev/gates

Run `python dev/gates/x <verb>` from the repository root (Python 3.11+, standard library only).
`x --help` lists the verbs, `x check --list` the checks.

## Adding a check

A check is `checks/<name>.py`, found by name:

- The first docstring line says what it enforces and since which step.
- `run(ctx)` returns one message per violation; an empty list means the rule holds.
- `ctx` (`Ctx` in `xlib/core.py`) is the repository or a fixture case. Read files and changes
  through it (`files`, `text`, `toml`, `changes`, `base_text`); git-reading checks use `ctx.repo`.
- `TREE_CHECK = False` keeps it out of `x check`; `review_record` runs in `x review --enforce`.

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

Files under `git/` are committed to a throwaway repository (`ctx.repo`, used by `pin` and
`inventory`). `modes.txt` lines `base|tree|work <git mode> <path>` set file modes (default 100644;
`tree` is the index, `work` the work tree, default `tree`), and `config core.fileMode false` turns
mode tracking off. `history.txt` lines `<git mode> <blob> <path>` are a path's entries in commits
after the pin (`pin`). `ledger-history/<n>/` is the tree of a commit after the base that changed the
red-zone ledger (`red_zone_report`). Other files (`records/`, `review-case.toml`) are read by their check.

## Review

- `--base` is the commit the change starts from: where the branch left its target
  (`git merge-base HEAD <target>`), or the last commit an earlier change's review settled. The
  default, the pin, also covers every earlier change. All rounds of one change use the same base.
- A round: `x review --base B`; fix each valid finding and commit, saying in the commit message how
  each finding was handled. A finding left unfixed on the final diff is settled with
  `x review --base B --dismiss REASON`.
- Fixing the findings of the last full round makes its record stale. Then run one verification
  round, `x review --base B --fixes-since H` (H: the head that round reviewed): the reviewer gets
  only `git diff H HEAD`, the round's findings and dismissal, and the fix commit messages. Its
  record (format 2) covers B and the final diff; `x review --enforce` accepts it only next to the
  full record of B..H with the findings and dismissal it was shown (enforced mode: base config),
  while `git diff H HEAD` is still the diff it reviewed. Verifying the same full round for another
  final diff is refused: fixes after a verification round need a full round.
