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

from xlib.core import git

DIR = "docs/adr"
README = f"{DIR}/README.md"
NAME = re.compile(r"^docs/adr/(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
TITLE = re.compile(r"^# (\d{4})\. (\S.*)$", re.M)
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
        if m:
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
    for num, f in sorted(_adrs(_base_adrs(ctx)).items()):
        old = ctx.base_text(f)
        if old and STATUS.search(old) and STATUS.search(old).group(1) == "Accepted":
            if not ctx.exists(f):
                errors.append(f"{f}: accepted ADR was moved or deleted")
            elif ctx.text(f) != old:
                errors.append(f"{f}: accepted ADR was edited; supersede it with a new ADR")
    return errors


def _base_adrs(ctx):
    if ctx.fixture:
        base = ctx.case / "base"
        return [p.relative_to(base).as_posix() for p in base.rglob("*.md")] if base.is_dir() else []
    return git("ls-tree", "-r", "--name-only", ctx.base_ref(), "--", DIR, cwd=ctx.root).split()
