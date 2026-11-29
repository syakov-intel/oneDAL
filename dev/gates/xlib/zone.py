#===============================================================================
# Copyright contributors to the oneDAL project
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#===============================================================================
"""Color zones from CODEOWNERS with the matching of PR 3938 (.github/workflows/inform_ai_level.yaml).

Each rule is checked alone with `git check-ignore --no-index`, the last matching rule wins,
the color is the text after the rule's last `#`, and a file no rule matches is yellow.
"""

from __future__ import annotations

import atexit
import difflib
import json
import re
import shutil
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .core import (CODEOWNERS, RED_LEDGER, Ctx, GateError, git, git_ok, glob_match, normalize, run, scratch_git_env,
                   sha256_text)

COLORS = ("blue", "green", "yellow", "red")
RANK = {c: i for i, c in enumerate(COLORS, 1)}


@dataclass(frozen=True)
class Rule:
    lineno: int
    pattern: str
    owners: tuple[str, ...]
    color: str | None
    text: str

    @property
    def where(self) -> str:
        return f"CODEOWNERS:{self.lineno} {self.pattern}"


def parse(text: str | None) -> list[Rule]:
    rules = []
    for lineno, line in enumerate((text or "").splitlines(), 1):
        parts = line.strip().split(None, 1)
        if not parts or parts[0].startswith("#"):
            continue
        rest = parts[1] if len(parts) > 1 else ""
        owners = []
        for tok in rest.split():
            if tok.startswith("#"):
                break
            owners.append(tok)
        color = rest.rsplit("#", 1)[1] if "#" in rest else None
        rules.append(Rule(lineno, parts[0], tuple(owners), color, line.rstrip()))
    return rules


_SCRATCH: dict[str, Path] = {}


def _scratch_repo() -> tuple[Path, dict]:
    # An empty repository with no outside git config, so only the rule under test can match.
    if "repo" not in _SCRATCH:
        tmp = Path(tempfile.mkdtemp(prefix="x-zone-"))
        atexit.register(shutil.rmtree, tmp, True)
        repo = tmp / "repo"
        repo.mkdir()
        env = scratch_git_env(tmp)
        run(["git", "init", "-q"], cwd=repo, env=env)
        _SCRATCH.update(repo=repo, env=env)
    return _SCRATCH["repo"], _SCRATCH["env"]


def _matches(rule: Rule, paths: list[str], repo: Path, env: dict) -> set[str]:
    rule_file = repo.parent / f"rule-{rule.lineno}"
    rule_file.write_text(rule.pattern + "\n", encoding="utf-8")
    # Case-sensitive like GitHub and the Linux runner of PR 3938, also on Windows and macOS.
    proc = run(
        ["git", "-c", "core.ignorecase=false", "-c", f"core.excludesFile={rule_file.as_posix()}",
         "check-ignore", "--no-index", "--stdin", "-z"],
        cwd=repo,
        input="\0".join(paths) + "\0",
        check=False,
        env=env,
    )
    if proc.returncode > 1:
        raise GateError(f"git check-ignore failed on {rule.where}: {proc.stderr.decode('utf-8', 'replace')}")
    return {p for p in proc.stdout.decode("utf-8", "replace").split("\0") if p}


def classify(rules: list[Rule], paths: list[str]) -> dict[str, Rule | None]:
    """Map each path to the last rule that matches it, or None."""
    owner: dict[str, Rule | None] = {p: None for p in paths}
    if not rules or not paths:
        return owner
    repo, env = _scratch_repo()
    with ThreadPoolExecutor(max_workers=8) as pool:
        hits = list(pool.map(lambda r: _matches(r, list(paths), repo, env), rules))
    for rule, matched in zip(rules, hits):
        for p in matched:
            owner[p] = rule
    return owner


def color_of(rule: Rule | None) -> str | None:
    """Zone color; None when the rule carries no known color (PR 3938 warns and skips it)."""
    if rule is None:
        return "yellow"
    return rule.color if rule.color in RANK else None


def level(colors) -> str:
    known = [c for c in colors if c in RANK]
    return max(known, key=RANK.get) if known else "none"


def mode(ctx: Ctx) -> str:
    return ctx.budgets().get("mode", "bring-up")


# Red-zone change report: a ledger reason is bound to one old -> new transition of a file, or with
# `since` to its latest part, since -> new, whose earlier reasons are in the ledger's git history.

ABSENT = "(absent)"


@dataclass
class RedChange:
    path: str
    status: str
    why_red: str
    values: list[str]
    old: str
    new: str
    reason: str | None
    problem: str | None
    since: str | None = None


def _flatten(prefix: str, value, out: dict):
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}.{k}" if prefix else k, v, out)
    else:
        out[prefix] = value


def _toml_values(old: str | None, new: str | None) -> list[str] | None:
    try:
        a, b = {}, {}
        _flatten("", tomllib.loads(old or ""), a)
        _flatten("", tomllib.loads(new or ""), b)
    except tomllib.TOMLDecodeError:
        return None

    def show(d, k):
        return json.dumps(d[k], default=str) if k in d else "(absent)"

    keys = sorted(k for k in set(a) | set(b) if (k in a) != (k in b) or a.get(k) != b.get(k))
    return [f"{k}: {show(a, k)} -> {show(b, k)}" for k in keys]


def values_changed(path: str, old: str | None, new: str | None) -> list[str]:
    if path.endswith(".toml"):
        vals = _toml_values(old, new)
        if vals:
            return vals
    diff = list(difflib.unified_diff((old or "").splitlines(), (new or "").splitlines(), lineterm="", n=0))
    # The first two lines are the ---/+++ file headers; a changed line may itself start with --- or +++.
    lines = [d for d in diff[2:] if d[:1] in "+-"]
    if lines:
        return lines
    if old is None or new is None:
        # An added or deleted empty file has no lines; say so instead of showing nothing.
        return [f"{'(absent)' if old is None else 'empty file'} -> {'(absent)' if new is None else 'empty file'}"]
    if old != new:
        return ["only line breaks changed (such as the final newline)"]
    return ["no change after LF normalization (line endings or file mode only)"]


def _digest(text: str | None, mode: str | None) -> str:
    """The ledger form of a file state: sha256 (LF), " mode <m>" unless 100644, or (absent)."""
    if text is None:
        return ABSENT
    return sha256_text(text) if mode in (None, "100644") else f"{sha256_text(text)} mode {mode}"


def _ledger_history(ctx: Ctx) -> list:
    """(commit, ledger text, path -> (text, mode)) for each commit after the base that changed the ledger,
    parents first; a fixture lists such commits as trees ledger-history/<n>/, a linear history."""
    if "ledger_history" not in ctx._cache:
        out = []
        if ctx.fixture:
            dirs = sorted(x for x in (ctx.case / "ledger-history").glob("*") if x.is_dir())
            for i, d in enumerate(dirs):
                def at(rel, d=d):
                    f = d / rel
                    return (normalize(f.read_text(encoding="utf-8")), "100644") if f.is_file() else (None, None)
                out.append((i, at(RED_LEDGER)[0] or "", at))
        else:
            # --full-history keeps side branches a merge resolved to the other parent's ledger.
            for sha in git("log", "--full-history", "--topo-order", "--reverse", "--format=%H",
                           f"{ctx.base_ref()}..HEAD", "--", RED_LEDGER, cwd=ctx.root).split():
                def at(rel, sha=sha):
                    proc = run(["git", "show", f"{sha}:{rel}"], cwd=ctx.root, check=False)
                    if proc.returncode != 0:
                        return None, None
                    mode = git("ls-tree", sha, "--", rel, cwd=ctx.root).split()
                    return normalize(proc.stdout.decode("utf-8", "replace")), (mode[0] if mode else None)
                out.append((sha, at(RED_LEDGER)[0] or "", at))
        ctx._cache["ledger_history"] = out
    return ctx._cache["ledger_history"]


def _held_news(ctx: Ctx, path: str, old: str) -> set[str]:
    """The new of each entry for path that held in a ledger committed after the base: the same old, a
    reason, the file's state in that commit as new, no since or one such an entry gave in an ancestor
    commit, and the only entry for path in that ledger."""
    def before(a, b) -> bool:
        return a < b if ctx.fixture else git_ok("merge-base", "--is-ancestor", a, b, cwd=ctx.root)

    held: dict[str, list] = {}
    for commit, text, at in _ledger_history(ctx):
        try:
            change = tomllib.loads(text).get("change", [])
        except tomllib.TOMLDecodeError:
            continue
        entries = [e for e in change if isinstance(e, dict) and e.get("path") == path] if isinstance(change, list) else []
        for e in entries if len(entries) == 1 else []:
            if e.get("old") != old:
                continue
            if not (isinstance(e.get("reason"), str) and e["reason"].strip()) or e.get("new") != _digest(*at(path)):
                continue
            since = e.get("since")
            if "since" in e and not (isinstance(since, str) and any(before(c, commit) for c in held.get(since, []))):
                continue
            held.setdefault(e["new"], []).append(commit)
    return set(held)


def red_changes(ctx: Ctx) -> list[RedChange]:
    changes = ctx.changes()
    paths = [p for _, p in changes]
    new_rules = parse(ctx.text(CODEOWNERS) if ctx.exists(CODEOWNERS) else None)
    base_rules = parse(ctx.base_text(CODEOWNERS))
    now, before = classify(new_rules, paths), classify(base_rules, paths)
    red_globs = ctx.budgets().get("zones", {}).get("red", [])
    ledger, twice, out = {}, set(), []
    change = ctx.toml(RED_LEDGER, default={}).get("change", [])
    # A malformed ledger is reported like a stale entry, not raised.
    if not isinstance(change, list) or not all(isinstance(e, dict) and isinstance(e.get("path"), str) for e in change):
        out.append(RedChange(RED_LEDGER, "-", "ledger", [], "", "", None, "`change` must be an array of tables, each with a path string"))
        change = [e for e in change if isinstance(e, dict) and isinstance(e.get("path"), str)] if isinstance(change, list) else []
    for entry in change:
        twice |= {entry["path"]} & set(ledger)
        ledger[entry["path"]] = entry
    for status, path in changes:
        why = []
        if color_of(now[path]) == "red":
            why.append(now[path].where)
        if color_of(before[path]) == "red":
            why.append(f"base {before[path].where}")
        why += [f"budgets.toml zones.red {g}" for g in red_globs if glob_match(g, path)]
        if not why:
            continue
        old_text, new_text = ctx.base_text(path), ctx.text(path) if ctx.exists(path) else None
        old_mode, new_mode = ctx.base_mode(path), ctx.mode(path)
        old, new = _digest(old_text, old_mode), _digest(new_text, new_mode)
        entry = ledger.get(path)
        reason = (entry or {}).get("reason")
        reason = reason.strip() or None if isinstance(reason, str) else None
        problem = None
        if entry is None:
            problem = f"no entry in {RED_LEDGER}"
        elif path in twice:
            problem = f"listed more than once in {RED_LEDGER}"
        elif "old" not in entry or "new" not in entry:
            problem = f"entry in {RED_LEDGER} needs old and new (sha256 or {ABSENT})"
        elif entry.get("old") != old:
            problem = f"stale old sha256 in {RED_LEDGER}: {entry.get('old')} != {old}"
        elif entry.get("new") != new:
            problem = f"stale new sha256 in {RED_LEDGER}: {entry.get('new')} != {new}"
        elif reason is None:
            problem = f"empty reason (a non-empty string is required) in {RED_LEDGER}"
        elif "since" in entry and entry["since"] == new:
            problem = f"since equals new in {RED_LEDGER}: the reason covers no change"
        elif "since" in entry and (not isinstance(entry["since"], str) or entry["since"] not in _held_news(ctx, path, old)):
            problem = (f"since {entry['since']} in {RED_LEDGER} is not the new of an entry for this path that held "
                       f"in a ledger committed after the base (same old, a reason, the file's sha256 in that commit); "
                       f"omit since when the reason covers old -> new")
        values = values_changed(path, old_text, new_text)
        if old_mode and new_mode and old_mode != new_mode:
            values = [f"mode: {old_mode} -> {new_mode}"] + [v for v in values if not v.startswith("no change after")]
        since = entry.get("since") if entry and isinstance(entry.get("since"), str) else None
        out.append(RedChange(path, status, "; ".join(why), values, old, new, reason, problem, since))
    listed = {c.path for c in out}
    for path in sorted(set(ledger) - listed):
        out.append(RedChange(path, "-", "ledger only", [], "", "", None, f"{RED_LEDGER} lists a path that is not a changed red file"))
    return out


def render_report(ctx: Ctx, items: list[RedChange]) -> str:
    base = "fixture" if ctx.fixture else ctx.base_ref()[:12]
    lines = [f"Red-zone change report (mode {mode(ctx)}, base {base})"]
    if not items:
        lines.append("  no would-be-red file changed")
    for c in items:
        lines.append(f"{c.path} [{c.status}] red by: {c.why_red}")
        if c.status != "-":
            lines.append(f"  sha256: {c.old} -> {c.new}")
        if c.since:
            lines.append(f"  reason for {c.since} -> {c.new} (earlier: git log -p --full-history -- {RED_LEDGER}): "
                         f"{c.reason or '(none)'}")
        else:
            lines.append(f"  reason: {c.reason or '(none)'}")
        if c.problem:
            lines.append(f"  PROBLEM: {c.problem}")
        lines += [f"  {v}" for v in c.values]
    return "\n".join(lines)


def split_github_errors(errors: list[dict], pushed_text: str, base_text: str | None) -> tuple[list[dict], list[dict]]:
    """Split GitHub CODEOWNERS errors into (blocking, inherited).

    Inherited: an unknown owner on a rule whose pattern the base file gives that same owner (an
    upstream owner without write access in a fork). Anything else blocks.
    """
    at_line = {r.lineno: r for r in parse(pushed_text)}
    base_owners: dict[str, set[str]] = {}
    for r in parse(base_text):
        base_owners.setdefault(r.pattern, set()).update(r.owners)
    blocking, inherited = [], []
    for e in errors:
        first = (e.get("message") or "").splitlines()[0] if e.get("message") else ""
        owners = re.findall(r"@[\w./-]*\w", first)
        rule = at_line.get(e.get("line"))
        known = (e.get("kind") == "Unknown owner" and rule is not None and owners
                 and all(o in rule.owners and o in base_owners.get(rule.pattern, set()) for o in owners))
        (inherited if known else blocking).append(e)
    return blocking, inherited


def github_errors(repo_ref: str) -> tuple[list[dict], str]:
    """CODEOWNERS errors GitHub reports for OWNER/REPO@REF and the file at that ref (needs `gh`)."""
    repo, _, ref = repo_ref.partition("@")
    if not ref:
        raise GateError("give OWNER/REPO@REF")
    url = f"repos/{repo}/codeowners/errors?ref={ref}"
    errors = json.loads(run(["gh", "api", url]).stdout.decode("utf-8", "replace")).get("errors", [])
    raw = run(["gh", "api", "-H", "Accept: application/vnd.github.raw", f"repos/{repo}/contents/.github/CODEOWNERS?ref={ref}"])
    return errors, raw.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
