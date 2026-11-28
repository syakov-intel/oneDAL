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
"""Repository context, git and TOML helpers, check discovery and the fixture runner."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

GATES = Path(__file__).resolve().parents[1]
REPO = GATES.parents[1]
CHECKS_DIR = GATES / "checks"
FIXTURES_DIR = GATES / "fixtures"
BUDGETS = "dev/gates/budgets.toml"
PIN = "dev/gates/pin.toml"
CODEOWNERS = ".github/CODEOWNERS"
RED_LEDGER = "dev/gates/red-zone-changes.toml"
VERBS = ("build", "test", "bench", "verify", "check", "zone", "review")
TRACERS = ("T0", "T1", "T2", "T3", "T4a", "T4b", "T4c", "G", "T5", "T6")


class GateError(Exception):
    """A gate cannot run (bad input, missing tool); reported without a traceback."""


_GIT_LOCATION = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX"}


def run(cmd, cwd=REPO, input=None, check=True, env=None) -> subprocess.CompletedProcess:
    """Run a command; git always finds its repository from cwd, never from GIT_DIR and the like."""
    data = input.encode("utf-8") if isinstance(input, str) else input
    if env is None:
        env = {k: v for k, v in os.environ.items() if k.upper() not in _GIT_LOCATION}
    proc = subprocess.run(cmd, cwd=cwd, input=data, capture_output=True, check=False, env=env)
    if check and proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise GateError(f"{' '.join(map(str, cmd))} failed ({proc.returncode}): {err}")
    return proc


def git(*args, cwd=REPO, input=None, check=True) -> str:
    out = run(["git", *args], cwd=cwd, input=input, check=check).stdout
    return out.decode("utf-8", "replace")


def git_ok(*args, cwd=REPO) -> bool:
    return run(["git", *args], cwd=cwd, check=False).returncode == 0


def scratch_git_env(scratch: Path, **extra) -> dict[str, str]:
    """Environment for git in a scratch repository: no GIT_* overrides, no system or global config."""
    empty = scratch / ".x-empty-gitconfig"
    empty.write_text("", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(empty), **extra)
    return env


def normalize(text: str) -> str:
    return text.replace("\r\n", "\n")


def sha256_text(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


_GLOB_CACHE: dict[str, re.Pattern] = {}


def glob_regex(pattern: str) -> re.Pattern:
    """Translate a path glob (`**`, `*`, `?`, `[...]`) to a regex over posix paths."""
    if pattern in _GLOB_CACHE:
        return _GLOB_CACHE[pattern]
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = pattern.find("]", i + 1)
            if j < 0:
                out.append(re.escape(c))
                i += 1
            else:
                out.append("[" + pattern[i + 1 : j].replace("!", "^", 1) + "]")
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    rx = re.compile("".join(out) + r"\Z")
    _GLOB_CACHE[pattern] = rx
    return rx


def glob_match(pattern: str, path: str) -> bool:
    return glob_regex(pattern).match(path) is not None


@dataclass
class Ctx:
    """The tree a check reads: the repository (real mode) or a fixture case."""

    root: Path
    repo: Path = REPO
    base: str | None = None
    case: Path | None = None
    repo_head: str | None = None
    opts: dict = field(default_factory=dict)
    _cache: dict = field(default_factory=dict)

    @property
    def fixture(self) -> bool:
        return self.case is not None

    def path(self, rel: str) -> Path:
        return self.root / rel

    def exists(self, rel: str) -> bool:
        return self.path(rel).exists()

    def text(self, rel: str) -> str:
        return normalize(self.path(rel).read_text(encoding="utf-8"))

    def toml(self, rel: str, default=None) -> dict:
        if not self.exists(rel):
            if default is not None:
                return default
            raise GateError(f"missing {rel}")
        try:
            return tomllib.loads(self.text(rel))
        except tomllib.TOMLDecodeError as e:
            raise GateError(f"{rel}: {e}") from e

    def budgets(self) -> dict:
        if "budgets" not in self._cache:
            self._cache["budgets"] = self.toml(BUDGETS, default={})
        return self._cache["budgets"]

    def pin_sha(self) -> str:
        if self.repo_head:
            return self.repo_head
        sha = self.toml(PIN).get("pin", {}).get("sha", "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise GateError(f"{PIN}: [pin].sha must be a full commit SHA")
        return sha

    def base_ref(self) -> str:
        return self.base or self.pin_sha()

    def files(self) -> list[str]:
        """Every file of the tree, posix-relative, minus budgets.toml [scan].exclude."""
        if "files" not in self._cache:
            if self.fixture:
                found = [p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file()]
            else:
                out = git("ls-files", "-co", "--exclude-standard", "-z", cwd=self.root)
                found = [f for f in out.split("\0") if f and (self.root / f).is_file()]
            excl = self.budgets().get("scan", {}).get("exclude", [])
            self._cache["files"] = sorted(f for f in set(found) if not any(glob_match(g, f) for g in excl))
        return self._cache["files"]

    def changes(self) -> list[tuple[str, str]]:
        """(status, path) for every file added (A), modified (M) or deleted (D) since the base."""
        if "changes" in self._cache:
            return self._cache["changes"]
        result: list[tuple[str, str]] = []
        if self.fixture:
            listing = self.case / "changes.txt"
            if listing.exists():
                for line in normalize(listing.read_text(encoding="utf-8")).splitlines():
                    if line.strip():
                        status, path = line.split(None, 1)
                        result.append((status, path.strip()))
        else:
            out = git("diff", "--name-status", "--no-renames", "-z", self.base_ref(), "--", cwd=self.root)
            parts = [p for p in out.split("\0") if p]
            for status, path in zip(parts[0::2], parts[1::2]):
                result.append((status[0], path))
            out = git("ls-files", "--others", "--exclude-standard", "-z", cwd=self.root)
            result += [("A", f) for f in out.split("\0") if f]
        self._cache["changes"] = sorted(set(result), key=lambda sp: sp[1])
        return self._cache["changes"]

    def base_text(self, rel: str) -> str | None:
        if self.fixture:
            p = self.case / "base" / rel
            return normalize(p.read_text(encoding="utf-8")) if p.exists() else None
        proc = run(["git", "show", f"{self.base_ref()}:{rel}"], cwd=self.root, check=False)
        return normalize(proc.stdout.decode("utf-8", "replace")) if proc.returncode == 0 else None


@dataclass
class Check:
    name: str
    doc: str
    run: Callable[[Ctx], list[str]]
    tree: bool


def discover() -> list[Check]:
    checks = []
    for path in sorted(CHECKS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"xchecks_{path.stem}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        doc = (mod.__doc__ or "").strip().splitlines()[0] if mod.__doc__ else ""
        checks.append(Check(path.stem, doc, mod.run, getattr(mod, "TREE_CHECK", True)))
    return checks


def fixture_ctx(case: Path) -> tuple[Ctx, Callable[[], None]]:
    """Context for one fixture case; a `git/` directory becomes a throwaway repository."""
    ctx = Ctx(root=case / "tree", case=case)
    src = case / "git"
    if not src.is_dir():
        return ctx, lambda: None
    tmp = Path(tempfile.mkdtemp(prefix="x-fixture-"))
    repo = tmp / "repo"
    shutil.copytree(src, repo)
    env = scratch_git_env(tmp, GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z")
    ident = ["-c", "user.name=fixture", "-c", "user.email=fixture@invalid", "-c", "core.autocrlf=false",
             "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={(tmp / 'no-hooks').as_posix()}"]
    run(["git", "init", "-q", "--object-format=sha1"], cwd=repo, env=env)
    run(["git", *ident, "add", "-A"], cwd=repo, env=env)
    run(["git", *ident, "commit", "-q", "-m", "fixture"], cwd=repo, env=env)
    ctx.repo = repo
    ctx.repo_head = run(["git", "rev-parse", "HEAD"], cwd=repo, env=env).stdout.decode().strip()
    return ctx, lambda: shutil.rmtree(tmp, ignore_errors=True)


def run_fixtures(checks: list[Check], only: set[str] | None = None) -> int:
    """Run each check on its pass*/fail* cases; a fail case must fail with every line of expect.txt."""
    bad = 0
    names = {c.name for c in checks}
    for orphan in sorted(p.name for p in FIXTURES_DIR.iterdir() if p.is_dir() and p.name not in names):
        print(f"FAIL fixtures/{orphan}: no check of that name")
        bad += 1
    for chk in checks:
        if only and chk.name not in only:
            continue
        cdir = FIXTURES_DIR / chk.name
        cases = sorted(p for p in cdir.iterdir() if p.is_dir()) if cdir.is_dir() else []
        kinds = {c.name.split("_")[0] for c in cases}
        if not {"pass", "fail"} <= kinds or kinds - {"pass", "fail"}:
            print(f"FAIL {chk.name}: cases in {cdir.relative_to(REPO).as_posix()} are pass* or fail*, at least one of each")
            bad += 1
            continue
        for case in cases:
            label = f"{chk.name}/{case.name}"
            expect_file = case / "expect.txt"
            if case.name.startswith("fail") and not expect_file.exists():
                print(f"FAIL {label}: a fail case names its expected messages in expect.txt")
                bad += 1
                continue
            ctx, cleanup = fixture_ctx(case)
            try:
                msgs = chk.run(ctx)
            except Exception as e:  # noqa: BLE001
                msgs = [f"error: {type(e).__name__}: {e}"]
            finally:
                cleanup()
            if case.name.startswith("pass"):
                ok = not msgs
                why = "; ".join(msgs)
            else:
                expect = [l for l in normalize(expect_file.read_text(encoding="utf-8")).splitlines() if l.strip()]
                joined = "\n".join(msgs)
                missing = [e for e in expect if e not in joined]
                ok = bool(expect) and not missing and not joined.startswith("error:")
                why = "check passed" if not msgs else f"missing expected {missing}; got: {joined}"
            print(f"{'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f": {why}"))
            bad += 0 if ok else 1
    return bad
