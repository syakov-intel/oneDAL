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
"""Algorithm specs (dev/formal/<algo>/spec.md): parse, validate evidence links, run evidence."""

from __future__ import annotations

import errno
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

from .core import TRACERS, Ctx

FIELDS = ("Statement", "Assumptions", "Evidence", "Tier")
TIERS = ("fast", "slow")
STATUSES = ("draft", "accepted")
_PROP = re.compile(r"^ {0,3}### P(\d+)\.\s+(\S.*)$")
_FIELD = re.compile(r"^(Statement|Assumptions|Evidence|Run|Tier):\s*(.*)$")
_STATUS = re.compile(r"^Status:\s*(\S+)\s*$")
# CommonMark block starts: a code fence, an ATX heading, a setext underline (after paragraph text).
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
_SETEXT = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_PENDING = re.compile(r"^pending\s+(\S+?):\s*(\S.*)$")
_LINK = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
_CODE = re.compile(r"`([^`]+)`")
FORMAL = "dev/formal/"
PYTHONS = ("python", "python3")
# The runner forms a Run step may take. Options are allow-listed because some (--version,
# --help, --nobuild, --collect-only, ...) exit 0 without running anything.
FORMS = ("bazel test //<package>:<target>", "pytest <path>", "python -m pytest <path>",
         "python <script under dev/formal/>", "sh <script under dev/formal/>", "lake build", "lake env lean <file>")
BAZEL_STARTUP = ("--batch", "--nohome_rc", "--nosystem_rc", "--output_base=", "--output_user_root=")
BAZEL_TEST = ("--config=", "--test_output=", "--verbose_failures", "--nocache_test_results", "--device=")
PYTEST = ("-q", "-v", "-x", "-s")


@dataclass
class Prop:
    num: int
    title: str
    line: int
    fields: dict[str, str] = field(default_factory=dict)

    @property
    def pending(self) -> re.Match | None:
        return _PENDING.match(self.fields.get("Evidence", ""))

    @property
    def command(self) -> str | None:
        m = _CODE.search(self.fields.get("Run", ""))
        return m.group(1) if m else None


def specs(ctx: Ctx) -> list[str]:
    """Spec paths; directories starting with `_` (the template) are skipped."""
    rx = re.compile(r"^dev/formal/([^/_][^/]*)/spec\.md$")
    return [f for f in ctx.files() if rx.match(f)]


def parse(text: str) -> tuple[str | None, list[Prop]]:
    """(status, properties). As in Markdown, fenced code is never read, and a property's fields end
    at the next heading, so a property cannot take fields from an example or a later section."""
    status, props, current, fence, para = None, [], None, "", False
    for i, line in enumerate(text.splitlines(), 1):
        if fence:
            # A closing fence repeats the opening character at least as many times, with nothing after it.
            if re.match(rf"^ {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$", line):
                fence = ""
            continue
        om = _FENCE.match(line)
        if om and not (om.group(1)[0] == "`" and "`" in om.group(2)):
            fence, para = om.group(1), False
            continue
        pm = _PROP.match(line)
        if pm:
            current, para = Prop(int(pm.group(1)), pm.group(2), i), False
            props.append(current)
            continue
        if _HEADING.match(line) or (para and _SETEXT.match(line)):
            current, para = None, False
            continue
        para = bool(line.strip())
        sm = _STATUS.match(line)
        if sm and status is None:
            status = sm.group(1)
        fm = _FIELD.match(line)
        if fm and current:
            current.fields.setdefault(fm.group(1), fm.group(2).strip())
    return status, props


_STARLARK = re.compile(
    r'"""(?:[^"\\]|\\[\s\S]|"(?!""))*"""'
    r"|'''(?:[^'\\]|\\[\s\S]|'(?!''))*'''"
    r'|"(?:[^"\\\n]|\\.)*"'
    r"|'(?:[^'\\\n]|\\.)*'"
    r"|#[^\n]*|\w+|\S"
)


def _targets(build: str) -> set[str]:
    """Names given as `name = "..."` keyword arguments inside a call; comments, strings and top-level
    assignments never count."""
    toks = [m.group(0) for m in _STARLARK.finditer(build) if not m.group(0).startswith("#")]
    names, depth = set(), 0
    for i, tok in enumerate(toks):
        depth += {"(": 1, ")": -1}.get(tok, 0)
        c = toks[i + 2] if i + 2 < len(toks) else ""
        if depth > 0 and tok == "name" and toks[i + 1 : i + 2] == ["="] and c[:1] in "\"'" and not c.startswith(("\"\"\"", "'''")):
            names.add(c[1:-1])
    return names


def _allowed(opt: str, allowed: tuple[str, ...]) -> bool:
    return any(opt == a or (a.endswith("=") and opt.startswith(a)) for a in allowed)


def _resolve(cwd: str, p: str) -> str | None:
    """Repository-relative path of p given relative to cwd; None if absolute or outside."""
    if not p or p.startswith(("/", "~")) or "\\" in p or re.match(r"^[A-Za-z]:", p):
        return None
    q = posixpath.normpath(posixpath.join(cwd, p))
    return "" if q == "." else None if q == ".." or q.startswith("../") else q


class _Steps:
    """Checks the steps of one Run command and collects the paths they run (scopes)."""

    def __init__(self, ctx: Ctx):
        self.ctx, self.cwd, self.errors, self.scopes = ctx, "", [], []

    def existing(self, arg: str) -> str | None:
        p = _resolve(self.cwd, arg)
        return p if p is not None and self.ctx.exists(p) else None

    def script(self, script: str, args: list[str]) -> None:
        p = self.existing(script)
        if p is None or not self.ctx.path(p).is_file():
            self.errors.append(f"script {script} not found")
        elif not p.startswith(FORMAL):
            self.errors.append(f"{script} is not a script under {FORMAL}")
        else:
            # The script and the existing paths it is given; whether it reads them is up to the script.
            self.scopes += [p] + [q for a in args if not a.startswith("-") and (q := self.existing(a))]

    def bazel(self, args: list[str]) -> None:
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if not _allowed(args[i], BAZEL_STARTUP):
                self.errors.append(f"bazel startup option {args[i]} is not allowed ({', '.join(BAZEL_STARTUP)})")
            i += 1
        if args[i : i + 1] != ["test"]:
            self.errors.append("bazel must run test")
            return
        labels = [a for a in args[i + 1 :] if a.startswith("//")]
        for a in args[i + 1 :]:
            if a.startswith("-") and not _allowed(a, BAZEL_TEST):
                self.errors.append(f"bazel test option {a} is not allowed ({', '.join(BAZEL_TEST)})")
            elif not a.startswith(("-", "//")):
                self.errors.append(f"bazel test takes //<package>:<target> labels, not {a}")
        if not labels:
            self.errors.append("bazel test names no //<package>:<target>")
        for label in labels:
            pkg, _, target = label[2:].partition(":")
            target = target or pkg.rsplit("/", 1)[-1]
            build = next((f"{pkg}/{b}" for b in ("BUILD", "BUILD.bazel") if self.ctx.exists(f"{pkg}/{b}")), None)
            if build is None:
                self.errors.append(f"Bazel package {pkg} not found")
            elif target not in _targets(self.ctx.text(build)):
                self.errors.append(f"Bazel target //{pkg}:{target} is not defined in {build}")
            else:
                self.scopes.append(pkg)

    def pytest(self, args: list[str]) -> None:
        paths = [a for a in args if not a.startswith("-")]
        self.errors += [f"pytest option {a} is not allowed ({', '.join(PYTEST)})"
                        for a in args if a.startswith("-") and a not in PYTEST]
        if not paths:
            self.errors.append("pytest names no test path")
        for a in paths:
            p = self.existing(a.split("::", 1)[0])
            if p is None:
                self.errors.append(f"path {a} not found")
            else:
                self.scopes.append(p)

    def lake(self, args: list[str]) -> None:
        if not any(self.ctx.exists(posixpath.join(self.cwd, f)) for f in ("lakefile.toml", "lakefile.lean")):
            self.errors.append(f"lake needs a lakefile in {self.cwd or 'the repository root'}; cd to the Lake package first")
        elif args[:1] == ["build"] and not any(a.startswith("-") for a in args[1:]):
            self.scopes.append(self.cwd)
        elif args[:2] == ["env", "lean"] and len(args) == 3 and not args[2].startswith("-") and (p := self.existing(args[2])):
            self.scopes.append(p)
        else:
            self.errors.append("lake must run `lake build [<target>...]` or `lake env lean <existing file>`")

    def step(self, toks: list[str]) -> None:
        prog, args = toks[0], toks[1:]
        if prog == "bazel":
            self.bazel(args)
        elif prog == "pytest":
            self.pytest(args)
        elif prog in PYTHONS and args[:2] == ["-m", "pytest"]:
            self.pytest(args[2:])
        elif prog in PYTHONS and args[:1] == ["-c"]:
            self.errors.append(f"{prog} -c runs inline code, not the linked evidence")
        elif prog in PYTHONS + ("sh", "bash"):
            if not args or args[0].startswith("-"):
                self.errors.append(f"{prog} runs a script under {FORMAL} directly, without {prog} options")
            else:
                self.script(args[0], args[1:])
        elif prog == "lake":
            self.lake(args)
        elif "/" in prog:
            self.script(prog, args)
        else:
            self.errors.append(f"{prog} is not a test runner; a step is one of: {'; '.join(FORMS)}")


def _command_scopes(ctx: Ctx, cmd: str) -> tuple[list[str], list[str]]:
    """(errors, scopes): steps joined by `&&` only, each `cd <dir>` or one of FORMS. A scope is a
    Bazel package, a Lake package, a test path or a script (with its path arguments) that a step runs."""
    if re.search(r"\|\||(?<!&)&(?!&)|;|\||[<>`$]", cmd):
        return ["join steps with && only (no ||, |, ;, &, redirection or substitution), "
                "so a failing runner fails the command"], []
    steps, runs = _Steps(ctx), 0
    for seg in cmd.split("&&"):
        try:
            toks = shlex.split(seg)
        except ValueError as e:
            return [f"not a valid command: {e}"], []
        if not toks:
            steps.errors.append("empty step")
        elif toks[0] == "cd":
            p = steps.existing(toks[1]) if len(toks) == 2 else None
            if p is None or not ctx.path(p).is_dir():
                steps.errors.append(f"cd needs one directory of the repository, not {' '.join(toks[1:]) or 'nothing'}")
            else:
                steps.cwd = p
        else:
            runs += 1
            steps.step(toks)
    if not runs:
        steps.errors.append("no step runs anything besides cd")
    return steps.errors, steps.scopes


def validate(ctx: Ctx, rel: str) -> list[str]:
    status, props = parse(ctx.text(rel))
    here = posixpath.dirname(rel)
    errors = []
    if status not in STATUSES:
        errors.append(f"{rel}: needs a 'Status: draft|accepted' line")
    if not props:
        errors.append(f"{rel}: no '### P<n>. <title>' properties")
    for want, p in enumerate(props, 1):
        where = f"{rel}:{p.line} P{p.num}"
        if p.num != want:
            errors.append(f"{where}: properties must be numbered 1..n in order (expected P{want})")
        for name in FIELDS:
            if not p.fields.get(name):
                errors.append(f"{where}: missing '{name}:'")
        if p.fields.get("Tier") and p.fields["Tier"] not in TIERS:
            errors.append(f"{where}: Tier must be one of {', '.join(TIERS)}")
        ev = p.fields.get("Evidence", "")
        if not ev:
            continue
        pend = p.pending
        if pend:
            if pend.group(1) not in TRACERS:
                errors.append(f"{where}: pending names unknown tracer {pend.group(1)!r} (one of {', '.join(TRACERS)})")
            if status == "accepted":
                errors.append(f"{where}: an accepted spec cannot have pending evidence")
            continue
        links = _LINK.findall(ev)
        if not links:
            errors.append(f"{where}: Evidence needs a link to runnable evidence or 'pending <tracer>: <what>'")
        linked = []
        for target in links:
            if re.match(r"^[a-z]+:", target):
                errors.append(f"{where}: evidence link {target} must be a repository path")
                continue
            path = target.split("#", 1)[0]
            full = posixpath.normpath(path.lstrip("/") if path.startswith("/") else posixpath.join(here, path))
            if not path or not ctx.exists(full):
                errors.append(f"{where}: evidence link {target} does not resolve ({full})")
            else:
                linked.append(full)
        cmd = p.command
        if not cmd:
            errors.append(f"{where}: linked evidence needs 'Run: `<command>`'")
            continue
        cmd_errors, scopes = _command_scopes(ctx, cmd)
        errors += [f"{where}: Run: {e}" for e in cmd_errors]
        for full in linked:
            if not cmd_errors and not any(full == s or full.startswith(s + "/") for s in scopes):
                errors.append(f"{where}: Run does not name {full}, nor a directory or Bazel package holding it")
    return errors


@dataclass
class Outcome:
    prop: Prop
    state: str
    detail: str = ""


def _missing_programs(ctx: Ctx, cmd: str) -> list[str]:
    """Programs of a validated command that are not available; a path is looked up from the cd before it."""
    missing, cwd = [], ""
    for seg in cmd.split("&&"):
        toks = shlex.split(seg)
        if toks[:1] == ["cd"]:
            cwd = _resolve(cwd, toks[1]) or ""
            continue
        prog = toks[0]
        found = ctx.exists(_resolve(cwd, prog) or prog) if "/" in prog else shutil.which(prog) is not None
        if not found:
            missing.append(prog)
    return missing


def _run_steps(ctx: Ctx, cmd: str) -> int:
    """Run a validated command step by step without a shell, so quoting is the same as in validation."""
    cwd = ""
    for seg in cmd.split("&&"):
        toks = shlex.split(seg)
        if toks[0] == "cd":
            cwd = _resolve(cwd, toks[1]) or ""
            continue
        prog = str(ctx.path(_resolve(cwd, toks[0]) or toks[0])) if "/" in toks[0] else shutil.which(toks[0])
        try:
            rc = subprocess.run([prog or toks[0], *toks[1:]], cwd=ctx.path(cwd)).returncode
        except OSError as e:
            # A POSIX shell runs an executable file without a shebang as a shell script.
            if e.errno == errno.ENOEXEC and os.name == "posix":
                rc = subprocess.run(["/bin/sh", prog, *toks[1:]], cwd=ctx.path(cwd)).returncode
            else:
                print(f"x verify: cannot run {toks[0]}: {e}", file=sys.stderr)
                rc = 126
        if rc:
            return rc
    return 0


def verify(ctx: Ctx, rel: str, tiers: tuple[str, ...], dry_run: bool) -> list[Outcome]:
    """Run the Run: command of every linked property in the given tiers."""
    _, props = parse(ctx.text(rel))
    out = []
    ran: dict[str, int] = {}
    for p in props:
        if p.fields.get("Tier") not in tiers:
            out.append(Outcome(p, "skipped", f"tier {p.fields.get('Tier')}"))
            continue
        if p.pending:
            out.append(Outcome(p, "pending", f"{p.pending.group(1)}: {p.pending.group(2)}"))
            continue
        cmd = p.command or ""
        missing = _missing_programs(ctx, cmd)
        if dry_run:
            out.append(Outcome(p, "listed", cmd))
        elif missing:
            out.append(Outcome(p, "unavailable", f"{', '.join(missing)} not found: {cmd}"))
        else:
            if cmd not in ran:
                ran[cmd] = _run_steps(ctx, cmd)
            out.append(Outcome(p, "passed" if ran[cmd] == 0 else "failed", cmd))
    return out
