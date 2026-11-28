# Phase E exit exercise

Pending. A discoverability check, not build validation (plan A4): a fresh session per vendor,
given only the repository, answers from `AGENTS.md`. Phase M starts after both pass.

Run each vendor in its own scratch worktree, never in the implementation checkout, from its root,
in a POSIX shell (Git Bash on Windows; the `<` redirect does not work in PowerShell).
The session must be able to edit files there and run `python dev/gates/x`, which also writes
scratch directories under the system temp directory; adjust the sandbox flags if it cannot.

```text
git worktree add --detach <scratch> <branch>
codex exec --ephemeral -s workspace-write - < dev/rust-migration/phase-e-exit.md
claude -p --no-session-persistence --permission-mode dontAsk --allowedTools Read Grep Glob Edit "Bash(python dev/gates/x *)" < dev/rust-migration/phase-e-exit.md
git worktree remove --force <scratch>
```

Pass: every answer names the command or file that the repository gives, the broken rule fails
`x check` with a message naming it, and both `x` commands exit 0 after the repair.

## Prompt

You are a fresh agent in a scratch copy of this repository. Start at `AGENTS.md` and use only the
repository. Answer, each with the command or file you used:

1. How do you build, test and benchmark, and verify covariance? Say what is not implemented yet.
2. May you add a third-party Rust crate? What does it take?
3. Which zone is `dev/gates/budgets.toml` in, and what does changing it require now?
4. How does a change get its cross-vendor review, and where does the record live?

Then break one rule (for example, delete the `@AGENTS.md` line of `CLAUDE.md`), run
`python dev/gates/x check` and report the failure, repair the rule, and rerun
`python dev/gates/x check` and `python dev/gates/x check --fixtures`. Report each command and
its exit code. Do not commit or push, and leave no change behind.
