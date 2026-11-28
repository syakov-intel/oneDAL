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

import posixpath
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field

from .core import TRACERS, Ctx

FIELDS = ("Statement", "Assumptions", "Evidence", "Tier")
TIERS = ("fast", "slow")
STATUSES = ("draft", "accepted")
_PROP = re.compile(r"^### P(\d+)\.\s+(\S.*)$")
_FIELD = re.compile(r"^(Statement|Assumptions|Evidence|Run|Tier):\s*(.*)$")
_STATUS = re.compile(r"^Status:\s*(\S+)\s*$", re.M)
_PENDING = re.compile(r"^pending\s+(\S+?):\s*(\S.*)$")
_LINK = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
_CODE = re.compile(r"`([^`]+)`")
_PATHLIKE = re.compile(r"^[\w.-]+(/[\w.*-]+)+/?$")
# Programs a Run command may start with; a set lists the subcommands that run tests.
RUNNERS = {"bazel": {"test", "run"}, "python": None, "python3": None, "lake": None, "sh": None, "bash": None, "java": None}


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
    m = _STATUS.search(text)
    props: list[Prop] = []
    for i, line in enumerate(text.splitlines(), 1):
        pm = _PROP.match(line)
        if pm:
            props.append(Prop(int(pm.group(1)), pm.group(2), i))
            continue
        fm = _FIELD.match(line)
        if fm and props:
            props[-1].fields.setdefault(fm.group(1), fm.group(2).strip())
    return (m.group(1) if m else None), props


def _runner_errors(ctx: Ctx, cmd: str) -> list[str]:
    """Steps joined by `&&` only; each is `cd`, a test runner from RUNNERS or a repository script."""
    if re.search(r"\|\||(?<!&)&(?!&)|;|\||[<>]", cmd):
        return ["join steps with && only (no ||, |, ;, & or redirection), so a failing runner fails the command"]
    errors, runs = [], 0
    for seg in cmd.split("&&"):
        toks = shlex.split(seg)
        if not toks or toks[0] == "cd":
            continue
        runs += 1
        prog, args = toks[0], toks[1:]
        if prog in RUNNERS:
            subs = RUNNERS[prog]
            first = next((a for a in args if not a.startswith("-")), None)
            if subs and first not in subs:
                errors.append(f"{prog} must run one of {', '.join(sorted(subs))}")
            if "-c" in args and prog != "bazel":
                errors.append(f"{prog} -c runs inline code, not the linked evidence")
        elif not ("/" in prog and ctx.exists(prog)):
            errors.append(f"{prog} is not a test runner ({', '.join(sorted(RUNNERS))}) or a repository script")
    if not runs:
        errors.append("no step runs anything besides cd")
    return errors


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


def _command_scopes(ctx: Ctx, cmd: str) -> tuple[list[str], list[str]]:
    """(errors, scopes): a scope is a Bazel package, a directory or a file that the command names."""
    errors, scopes = _runner_errors(ctx, cmd), []
    for tok in shlex.split(cmd, posix=True):
        if tok.startswith("//"):
            pkg, _, target = tok[2:].partition(":")
            target = target or pkg.rsplit("/", 1)[-1]
            build = next((f"{pkg}/{b}" for b in ("BUILD", "BUILD.bazel") if ctx.exists(f"{pkg}/{b}")), None)
            if build is None:
                errors.append(f"Bazel package {pkg} not found")
            elif target not in _targets(ctx.text(build)):
                errors.append(f"Bazel target //{pkg}:{target} is not defined in {build}")
            else:
                scopes.append(pkg)
        elif _PATHLIKE.match(tok) and "*" not in tok:
            path = tok.rstrip("/")
            if not ctx.exists(path):
                errors.append(f"path {tok} not found")
            else:
                scopes.append(path)
    return errors, scopes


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
    missing = []
    for seg in re.split(r"&&|\|\||;|\|", cmd):
        toks = shlex.split(seg)
        if not toks or toks[0] == "cd":
            continue
        prog = toks[0]
        found = ctx.exists(prog) if "/" in prog else shutil.which(prog) is not None
        if not found:
            missing.append(prog)
    return missing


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
                ran[cmd] = subprocess.run(cmd, shell=True, cwd=ctx.root).returncode
            out.append(Outcome(p, "passed" if ran[cmd] == 0 else "failed", cmd))
    return out
