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
"""Doc budgets (E3): budgeted docs stay within their line budget; added or edited ones are ASCII."""

from xlib.core import BUDGETS, glob_match


def run(ctx):
    lines = ctx.budgets().get("docs", {}).get("lines", {})
    if not lines:
        return [f"{BUDGETS}: no [docs.lines] budgets"]
    errors = []
    files = ctx.files()
    budgeted = set()
    for pattern, limit in lines.items():
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            errors.append(f"{BUDGETS}: docs.lines.{pattern!r} must be a positive integer")
            continue
        hits = [f for f in files if glob_match(pattern, f)]
        if not hits:
            errors.append(f"{BUDGETS}: docs.lines.{pattern!r} matches no file")
        for f in hits:
            budgeted.add(f)
            raw = ctx.path(f).read_bytes()
            n = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)
            if n > limit:
                errors.append(f"{f}: {n} lines, budget {limit} ({pattern})")
    touched = {p for s, p in ctx.changes() if s in "AM"}
    for f in sorted(budgeted & touched):
        raw = ctx.path(f).read_bytes()
        bad = next((i for i, b in enumerate(raw) if b > 127), None)
        if bad is not None:
            line = raw[:bad].count(b"\n") + 1
            errors.append(f"{f}:{line}: non-ASCII byte")
    return errors
