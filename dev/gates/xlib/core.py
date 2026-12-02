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

    def _fixture_modes(self) -> dict[tuple[str, str], str]:
        """modes.txt of a fixture case: lines `base|tree|work <mode> <path>` and `config core.fileMode
        <bool>`; tree is the index mode (default 100644), work the work-tree mode (default: tree)."""
        listing = self.case / "modes.txt"
        lines = normalize(listing.read_text(encoding="utf-8")).splitlines() if listing.exists() else []
        modes = {}
        for kind, a, b in (w for line in lines if len(w := line.split(None, 2)) == 3):
            if kind == "config":
                modes[(kind, a)] = b
            else:
                modes[(kind, b)] = a
        return modes

    def mode(self, rel: str) -> str | None:
        """Git file mode of rel in the work tree, as git status sees it; None if absent. With core.fileMode
        on (git's default when unset) a regular file's executable bit comes from the work tree."""
        if not self.exists(rel):
            return None
        if self.fixture:
            modes = self._fixture_modes()
            index, filemode = modes.get(("tree", rel), "100644"), modes.get(("config", "core.fileMode"), "")
        else:
            out = git("ls-files", "--stage", "--", rel, cwd=self.root).split()
            index = out[0] if out else "100644"
            if "filemode" not in self._cache:
                self._cache["filemode"] = git("config", "--bool", "core.fileMode", cwd=self.root, check=False).strip()
            filemode = self._cache["filemode"]
        if filemode == "false" or index not in ("100644", "100755"):
            return index
        if self.fixture:
            return modes.get(("work", rel), index)
        return "100755" if self.path(rel).stat().st_mode & 0o100 else "100644"

    def base_mode(self, rel: str) -> str | None:
        """Git file mode of rel at the base; None if absent."""
        if self.fixture:
            return self._fixture_modes().get(("base", rel), "100644") if (self.case / "base" / rel).exists() else None
        out = git("ls-tree", self.base_ref(), "--", rel, cwd=self.root).split()
        return out[0] if out else None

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
    runs_in: str = ""
    notes: Callable[[Ctx], list[str]] | None = None  # lines shown beside the verdict; they never fail it


def discover() -> list[Check]:
    checks = []
    for path in sorted(CHECKS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"xchecks_{path.stem}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        doc = (mod.__doc__ or "").strip().splitlines()[0] if mod.__doc__ else ""
        checks.append(Check(path.stem, doc, mod.run, getattr(mod, "TREE_CHECK", True), getattr(mod, "RUNS_IN", ""),
                            getattr(mod, "notes", None)))
    return checks


CASE_NAME = re.compile(r"^(pass|fail)(_[a-z0-9]+)*$")
CASE_KEYS = {"expect", "notes", "changes", "files"}


def _case_path(p: str) -> bool:
    parts = p.split("/")
    return bool(p) and "\\" not in p and ":" not in p and not p.startswith("/") and not {"", ".", ".."} & set(parts)


def load_cases(path: Path) -> dict[str, dict]:
    """fixtures/<check>/cases.toml -> {name: {"expect": [...], "notes": [...], "files": {path: text}}}.

    A case is [common] plus its own keys: `files` adds or replaces files (false drops a common
    one), `changes` replaces the common list and becomes changes.txt.
    """
    rel = path.relative_to(REPO).as_posix() if path.is_relative_to(REPO) else str(path)
    try:
        data = tomllib.loads(normalize(path.read_text(encoding="utf-8")))
    except tomllib.TOMLDecodeError as e:
        raise GateError(f"{rel}: {e}") from e
    common = data.pop("common", {})
    cases = data.pop("case", {})
    if data or set(common) - {"changes", "files"}:
        raise GateError(f"{rel}: only [common] and [case.<name>] tables, with {', '.join(sorted(CASE_KEYS))}")
    out = {}
    for name, case in cases.items():
        if not CASE_NAME.match(name) or not isinstance(case, dict) or set(case) - CASE_KEYS:
            raise GateError(f"{rel}: case {name!r} must be named pass* or fail* and hold only {', '.join(sorted(CASE_KEYS))}")
        files = {**common.get("files", {}), **case.get("files", {})}
        changes = case.get("changes", common.get("changes"))
        if changes is not None:
            files["changes.txt"] = "".join(f"{c}\n" for c in changes)
        for p, t in files.items():
            if not _case_path(p) or not (isinstance(t, str) or t is False):
                raise GateError(f"{rel}: case {name}: {p!r} must be a relative path to a string or false")
        for key in ("expect", "notes"):
            v = case.get(key, [])
            if not isinstance(v, list) or not all(isinstance(e, str) and e.strip() for e in v):
                raise GateError(f"{rel}: case {name}: {key} is a list of non-empty strings")
        out[name] = {"expect": case.get("expect", []), "notes": case.get("notes", []),
                     "files": {p: t for p, t in files.items() if t is not False}}
    return out


def write_case(case: dict, dest: Path) -> None:
    for p, text in case["files"].items():
        f = dest / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(text.encode("utf-8"))


def fixture_ctx(case: Path) -> tuple[Ctx, Callable[[], None]]:
    """Context for one fixture case; a `git/` directory becomes a throwaway repository (its first commit
    is opts["root_commit"]); `unmerged/` adds a commit on a branch from it that is never merged;
    `merge/side/` and `merge/main/` then add a commit on a side branch and one on the main line, merged
    with `-s ours`; `work/` files change the work tree, uncommitted. modes.txt lines `git|unmerged|side|main
    <mode> <path>` give a path that mode in that commit (120000: a symlink to the file's text)."""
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
    listing = case / "modes.txt"
    modes = [w for line in (normalize(listing.read_text(encoding="utf-8")).splitlines() if listing.exists() else [])
             if len(w := line.split(None, 2)) == 3]

    def commit(stage: str, message: str, *flags: str):
        run(["git", *ident, "add", "-A"], cwd=repo, env=env)
        mine = [(mode, rel) for kind, mode, rel in modes if kind == stage]
        for mode, rel in mine:
            blob = run(["git", "hash-object", "-w", "--", rel], cwd=repo, env=env).stdout.decode().strip()
            run(["git", *ident, "update-index", "--cacheinfo", f"{mode},{blob},{rel}"], cwd=repo, env=env)
        run(["git", *ident, "commit", "-q", *flags, "-m", message], cwd=repo, env=env)
        if mine:
            run(["git", *ident, "reset", "-q", "--hard"], cwd=repo, env=env)
    run(["git", "init", "-q", "--object-format=sha1"], cwd=repo, env=env)
    commit("git", "fixture")
    ctx.opts["root_commit"] = run(["git", "rev-parse", "HEAD"], cwd=repo, env=env).stdout.decode().strip()

    def overlay(src: Path):
        for f in sorted(src.rglob("*")) if src.is_dir() else []:
            if f.is_file():
                (repo / f.relative_to(src)).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, repo / f.relative_to(src))
    main = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo, env=env).stdout.decode().strip()
    if (case / "unmerged").is_dir():
        run(["git", *ident, "checkout", "-q", "-b", "unmerged"], cwd=repo, env=env)
        overlay(case / "unmerged")
        commit("unmerged", "unmerged")
        run(["git", *ident, "checkout", "-q", main], cwd=repo, env=env)
    if (case / "merge").is_dir():
        for branch, flags in (("side", ["checkout", "-q", "-b", "side"]), ("main", ["checkout", "-q", main])):
            run(["git", *ident, *flags], cwd=repo, env=env)
            overlay(case / "merge" / branch)
            commit(branch, branch, "--allow-empty")
        run(["git", *ident, "merge", "-q", "-s", "ours", "--no-edit", "side"], cwd=repo, env=env)
    overlay(case / "work")
    ctx.repo = repo
    ctx.repo_head = run(["git", "rev-parse", "HEAD"], cwd=repo, env=env).stdout.decode().strip()
    return ctx, lambda: shutil.rmtree(tmp, ignore_errors=True)


def run_fixtures(checks: list[Check], only: set[str] | None = None) -> int:
    """Run each check on the cases of fixtures/<check>/cases.toml, each written to a scratch
    directory; a pass case must report nothing, a fail case every line of its expect, and the
    check's notes every line of the case's notes."""
    bad = 0
    names = {c.name for c in checks}
    for entry in sorted(FIXTURES_DIR.iterdir()):
        if entry.name not in names:
            print(f"FAIL fixtures/{entry.name}: no check of that name")
            bad += 1
        elif not entry.is_dir() or sorted(p.name for p in entry.iterdir()) != ["cases.toml"]:
            print(f"FAIL fixtures/{entry.name}: a check's fixture directory holds only cases.toml")
            bad += 1
    for chk in checks:
        if only and chk.name not in only:
            continue
        cfile = FIXTURES_DIR / chk.name / "cases.toml"
        try:
            cases = load_cases(cfile) if cfile.is_file() else {}
        except GateError as e:
            print(f"FAIL {chk.name}: {e}")
            bad += 1
            continue
        if not {"pass", "fail"} <= {n.split("_")[0] for n in cases}:
            print(f"FAIL {chk.name}: {cfile.relative_to(REPO).as_posix()} needs at least one pass* and one fail* case")
            bad += 1
            continue
        for name in sorted(cases):
            label, expect = f"{chk.name}/{name}", cases[name]["expect"]
            if name.startswith("fail") != bool(expect):
                print(f"FAIL {label}: a fail case, and only a fail case, names its expected messages in expect")
                bad += 1
                continue
            want_notes, notes, notes_error = cases[name]["notes"], [], None
            tmp = Path(tempfile.mkdtemp(prefix="x-case-"))
            try:
                write_case(cases[name], tmp / name)
                ctx, cleanup = fixture_ctx(tmp / name)
                try:
                    msgs = chk.run(ctx)
                    try:
                        notes = chk.notes(ctx) if chk.notes else []
                    except Exception as e:  # noqa: BLE001
                        notes_error = f"notes raised {type(e).__name__}: {e}"
                finally:
                    cleanup()
            except Exception as e:  # noqa: BLE001
                msgs = [f"error: {type(e).__name__}: {e}"]
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            joined = "\n".join(msgs)
            if not expect:
                ok, why = not msgs, "; ".join(msgs)
            else:
                missing = [e for e in expect if e not in joined]
                ok = not missing and not joined.startswith("error:")
                why = "check passed" if not msgs else f"missing expected {missing}; got: {joined}"
            unseen = [n for n in want_notes if n not in "\n".join(notes)]
            if ok and notes_error:
                ok, why = False, notes_error
            elif ok and (unseen or (want_notes and not chk.notes)):
                ok, why = False, (f"missing expected notes {unseen}; notes: {' | '.join(notes)}" if chk.notes
                                  else "notes expected, but the check has no notes()")
            print(f"{'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f": {why}"))
            bad += 0 if ok else 1
    return bad
