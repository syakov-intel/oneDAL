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
"""Review record (E7): a fresh, cross-vendor record of the diff ends in AGREE (ADR 0011); run by `x review --enforce`."""

import contextlib
import os
import re
import shutil
import tempfile
import tomllib
from pathlib import Path

from xlib import review
from xlib.core import GateError, run as git_run, scratch_git_env

# Records live outside the tree, so `x check` leaves this to `x review --enforce` on the trusted base.
TREE_CHECK = False
RUNS_IN = "x review --enforce, on the trusted base"


def run(ctx):
    if ctx.fixture:
        meta = tomllib.loads((ctx.case / "review-case.toml").read_text(encoding="utf-8"))
        author, err = review.effective_author(meta.get("trailer_vendor"), meta.get("author_override"))
        if err:
            return [err]
        mode = meta.get("mode", "bring-up")
        # review-case.toml `diffs` ("<a>..<b>" = sha256, b = "HEAD" for the head) stands for git diff.
        diffs = meta.get("diffs")
        diff_of = (lambda a, b: diffs.get(f"{a}..{b}")) if isinstance(diffs, dict) else None
        # `ancestors` ("<a>..<b>": a is an ancestor of b) stands for the git history; a commit is its own.
        pairs = meta.get("ancestors")
        ancestor = (lambda a, b: a == b or f"{a}..{b}" in pairs) if isinstance(pairs, list) else None
        if "rerun" in meta:
            # The record `x review` writes after its reviewer ran again, under the same stem.
            rerun = meta["rerun"]
            review.save_record(ctx.case / "records", rerun["stem"], rerun["output"], rerun["record"])
        if "follow" in meta:
            with _caller_git_config(ctx.case, meta.get("caller_git_config", {})):
                return _follow(ctx, meta["follow"], author)
        records = review.load_records(ctx.case / "records")
        return review.enforce(records, meta["base_sha"], meta["diff_sha256"], author, mode, diff_of, ancestor)
    base = review.resolve(ctx.base_ref(), ctx.repo)
    head = review.resolve(ctx.opts.get("head", "HEAD"), ctx.repo)
    author, err = review.effective_author(review.author_vendor(base, head, ctx.repo), ctx.opts.get("author"))
    if err:
        return [err]
    dsha = review.diff_sha256(base, head, ctx.repo)
    mode = ctx.budgets().get("mode", "bring-up")
    return review.enforce(review.load_records(review.store(ctx.repo)), base, dsha, author, mode,
                          review.diff_checker(head, ctx.repo), review.ancestry_checker(head, ctx.repo))


@contextlib.contextmanager
def _caller_git_config(case: Path, config: dict):
    """Give the caller these git settings (review-case.toml `caller_git_config`, "section.key" = value) as
    global config (HOME, XDG_CONFIG_HOME, GIT_CONFIG_GLOBAL) and GIT_CONFIG_COUNT, for the scratch
    repository to ignore."""
    saved = dict(os.environ)
    if config:
        home = case / "caller-home"
        (home / ".config" / "git").mkdir(parents=True)
        for f in (home / ".gitconfig", home / ".config" / "git" / "config"):
            for key, value in config.items():
                git_run(["git", "config", "--file", str(f), key, value], cwd=case)
        os.environ.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                          GIT_CONFIG_GLOBAL=str(home / ".gitconfig"), GIT_CONFIG_COUNT=str(len(config)))
        for i, (key, value) in enumerate(config.items()):
            os.environ.update({f"GIT_CONFIG_KEY_{i}": key, f"GIT_CONFIG_VALUE_{i}": value})
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def _follow(ctx, follow: dict, author: str) -> list[str]:
    """The round `x review --fixes-since c<since>` follows, head the last commit, must be follow.round, and
    the other rounds it is shown follow.shown (default none): the trees commits/<n>/ become commits c0, c1,
    ... of a throwaway repository, and "<cN>" and "<cA..cB>" in records/ stand for their SHAs and diff
    sha256. The mode comes from the last tree's budgets.toml."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        env = scratch_git_env(Path(tmp), GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z")
        ident = ["-c", "user.name=fixture", "-c", "user.email=fixture@invalid", "-c", "core.autocrlf=false",
                 "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={(Path(tmp) / 'no-hooks').as_posix()}"]
        git_run(["git", "init", "-q", "--object-format=sha1"], cwd=repo, env=env)
        shas = []
        for tree in sorted((ctx.case / "commits").iterdir(), key=lambda d: int(d.name)):
            for old in [x for x in repo.iterdir() if x.name != ".git"]:
                shutil.rmtree(old) if old.is_dir() else old.unlink()
            shutil.copytree(tree, repo, dirs_exist_ok=True)
            git_run(["git", *ident, "add", "-A"], cwd=repo, env=env)
            git_run(["git", *ident, "commit", "-q", "--allow-empty", "-m", tree.name], cwd=repo, env=env)
            shas.append(git_run(["git", "rev-parse", "HEAD"], cwd=repo, env=env).stdout.decode().strip())

        def value(m: re.Match) -> str:
            a, b = m.group(1), m.group(2)
            return shas[int(a)] if b is None else review.diff_sha256(shas[int(a)], shas[int(b)], repo)
        # The reads x review makes use the scratch git environment too, not the caller's git config.
        saved = dict(os.environ)
        os.environ.clear()
        os.environ.update(env)
        try:
            for f in (ctx.case / "records").glob("*.json"):
                f.write_text(re.sub(r"<c(\d+)(?:\.\.c(\d+))?>", value, f.read_text(encoding="utf-8")), encoding="utf-8")
            scope, _ = review.verification_scope(shas[0], shas[follow["since"]], shas[-1], author, repo,
                                                 review.load_records(ctx.case / "records"))
        except GateError as e:
            return [str(e)]
        finally:
            os.environ.clear()
            os.environ.update(saved)
        if scope["prior"] != follow["round"]:
            return [f"x review would follow {scope['prior']}, not {follow['round']}"]
        shown = sorted(scope["shown"])
        return [] if shown == follow.get("shown", []) else [f"x review would also show {shown}, not {follow.get('shown', [])}"]
