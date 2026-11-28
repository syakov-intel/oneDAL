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
"""ADR index (E4): files follow the template, the README index matches them, accepted ADRs never change."""

import re

from xlib.core import git, normalize

DIR = "docs/adr"
README = f"{DIR}/README.md"
NAME = re.compile(r"^docs/adr/(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
TITLE = re.compile(r"\A# (\d{4})\. (\S.*)$", re.M)
STATUS = re.compile(r"^Status: (Proposed|Accepted|Deprecated)\s*$", re.M)
SECTIONS = ("Context", "Decision", "Evidence", "Consequences", "Supersedes")
ROW = re.compile(r"^\| \[(\d{4})\]\(([^)]+)\) \| (.+?) \| (.+?) \|\s*$")
SUPERSEDED = re.compile(r"^Superseded by (\d{4})$")


def _adrs(files):
    return {m.group(1): f for f in files if (m := NAME.match(f))}


def run(ctx):
    errors = []
    files = ctx.files()
    stray = [f for f in files if f.startswith(f"{DIR}/") and f != README and not NAME.match(f)]
    errors += [f"{f}: ADR files are named NNNN-kebab-title.md" for f in stray]
    numbered = [(m.group(1), f) for f in files if (m := NAME.match(f))]
    for num in sorted({n for n, _ in numbered if sum(n == k for k, _ in numbered) > 1}):
        errors.append(f"{DIR}: number {num} is used by {', '.join(f for n, f in numbered if n == num)}")
    adrs = _adrs(files)
    meta = {}
    for num, f in sorted(adrs.items()):
        text = ctx.text(f)
        t, s = TITLE.search(text), STATUS.search(text)
        if not t or t.group(1) != num:
            errors.append(f"{f}: first heading must be '# {num}. <title>'")
        if not s:
            errors.append(f"{f}: needs 'Status: Proposed|Accepted|Deprecated'")
        for sec in SECTIONS:
            if not re.search(rf"^## {sec}\s*$", text, re.M):
                errors.append(f"{f}: missing '## {sec}'")
        sup = re.search(r"^## Supersedes\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
        meta[num] = (t.group(2).strip() if t else "", s.group(1) if s else "", set(re.findall(r"\b(\d{4})\b", sup.group(1))) if sup else set())
    if not ctx.exists(README):
        return errors + [f"{README} is missing"]
    readme = ctx.text(README)
    block = re.search(r"<!-- index:start -->(.*?)<!-- index:end -->", readme, re.S)
    if not block:
        return errors + [f"{README}: no <!-- index:start --> ... <!-- index:end --> block"]
    rows = {}
    for line in block.group(1).splitlines():
        m = ROW.match(line)
        if m and m.group(1) in rows:
            errors.append(f"{README}: two index rows for {m.group(1)}")
        elif m:
            rows[m.group(1)] = m
        elif line.startswith("| ["):
            errors.append(f"{README}: malformed index row: {line}")
    for num in sorted(set(adrs) - set(rows)):
        errors.append(f"{README}: index has no row for {adrs[num]}")
    for num in sorted(set(rows) - set(adrs)):
        errors.append(f"{README}: index row {num} has no ADR file")
    for num in sorted(set(rows) & set(adrs)):
        m = rows[num]
        title, status, _ = meta[num]
        if m.group(2) != adrs[num].split("/")[-1]:
            errors.append(f"{README}: row {num} links {m.group(2)}, file is {adrs[num].split('/')[-1]}")
        if m.group(3).strip() != title:
            errors.append(f"{README}: row {num} title {m.group(3).strip()!r} differs from the ADR {title!r}")
        shown = m.group(4).strip()
        sup = SUPERSEDED.match(shown)
        if sup:
            new = sup.group(1)
            if new not in meta or num not in meta[new][2]:
                errors.append(f"{README}: row {num} says superseded by {new}, but ADR {new} does not list {num} under Supersedes")
        elif shown != status:
            errors.append(f"{README}: row {num} status {shown!r} differs from the ADR {status!r}")
    for new, (_, _, replaced) in sorted(meta.items()):
        for old in sorted(replaced - set(adrs)):
            errors.append(f"{adrs[new]}: supersedes {old}, but there is no ADR {old}")
        for old in sorted(replaced & set(rows)):
            if rows[old].group(4).strip() != f"Superseded by {new}":
                errors.append(f"{README}: ADR {new} supersedes {old}, so row {old} must say 'Superseded by {new}'")
    for f, frozen in sorted(_accepted(ctx).items()):
        if not ctx.exists(f):
            errors.append(f"{f}: accepted ADR was moved or deleted")
        elif ctx.text(f) != frozen:
            errors.append(f"{f}: accepted ADR was edited; supersede it with a new ADR")
    return errors


def _is_accepted(text):
    m = STATUS.search(text)
    return bool(m) and m.group(1) == "Accepted"


def _accepted(ctx):
    """ADR path -> its content in the first commit that has it Accepted, from the base on."""
    out = {}
    if ctx.fixture:
        base = ctx.case / "base"
        for p in sorted(base.rglob("*.md")) if base.is_dir() else []:
            rel, text = p.relative_to(base).as_posix(), normalize(p.read_text(encoding="utf-8"))
            if NAME.match(rel) and _is_accepted(text):
                out[rel] = text
        return out
    base = ctx.base_ref()
    for commit in [base] + git("rev-list", "--reverse", f"{base}..HEAD", "--", DIR, cwd=ctx.root).split():
        for f in git("ls-tree", "-r", "--name-only", commit, "--", DIR, cwd=ctx.root).split():
            if f not in out and NAME.match(f):
                text = normalize(git("show", f"{commit}:{f}", cwd=ctx.root))
                if _is_accepted(text):
                    out[f] = text
    return out
