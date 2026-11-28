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
"""Router (E3): AGENTS.md has the Rust backend section naming every verb; CLAUDE.md imports it."""

import re

from xlib.core import BUDGETS, VERBS


def run(ctx):
    cfg = ctx.budgets().get("router", {})
    heading = cfg.get("heading")
    if not heading:
        return [f"{BUDGETS}: [router].heading is not set"]
    if not ctx.exists("AGENTS.md"):
        return ["AGENTS.md is missing"]
    text = ctx.text("AGENTS.md")
    m = re.search(rf"^{re.escape(heading)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        return [f"AGENTS.md: no '{heading}' section"]
    section = m.group(1)
    errors = [f"AGENTS.md '{heading}': does not name `x {v}`" for v in VERBS if not re.search(rf"`[^`]*\bx {v}\b", section)]
    errors += [f"AGENTS.md '{heading}': does not link {p}" for p in cfg.get("links", []) if f"]({p}" not in section]
    limit = cfg.get("max_lines")
    if isinstance(limit, int) and section.strip().count("\n") + 1 > limit:
        errors.append(f"AGENTS.md '{heading}': {section.strip().count(chr(10)) + 1} lines, budget {limit}")
    if not ctx.exists("CLAUDE.md") or not re.search(r"^@AGENTS\.md\s*$", ctx.text("CLAUDE.md"), re.M):
        errors.append("CLAUDE.md must exist and import @AGENTS.md")
    return errors
