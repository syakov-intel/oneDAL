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
"""DAAL includes (T0): no cpp/oneapi/dal file starts to include DAAL headers, and their count only falls (ADR 0004).

The file set is the reuse inventory's metric (`daal_include_files`, xlib/inventory.py), on the work tree
and on the base commit. A file in the work tree's set but not the base's fails; so does a count above
budgets.toml `[legacy].daal_include_files`, a budget above the base's count, the base's budget or any
budget a commit after the base held, and a count below the budget, which is then lowered so a later
increase fails.
"""

import tomllib

from xlib.core import BUDGETS, git
from xlib.inventory import Tree, WorkTree, daal_include_files

KEY = "daal_include_files"


def _history(ctx) -> list[tuple[str, int]]:
    """(commit, budget) of each commit after the base that changed budgets.toml, side branches a merge
    dropped included (--full-history), lowest budget first; a fixture lists `<label> <budget>` lines in
    budget-history.txt or commits them under merge/ (dev/gates/README.md)."""
    out = []
    f = ctx.case / "budget-history.txt" if ctx.fixture else None
    if f and f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            label, value = line.split()
            out.append((label, int(value)))
        return sorted(out, key=lambda x: x[1])
    repo, base = (ctx.repo, ctx.opts["root_commit"]) if ctx.fixture else (ctx.root, ctx.base_ref())
    if ctx.fixture and base == ctx.repo_head:
        return out
    for sha in git("log", "--full-history", "--format=%H", f"{base}..HEAD", "--", BUDGETS, cwd=repo).split():
        try:
            value = tomllib.loads(git("show", f"{sha}:{BUDGETS}", cwd=repo)).get("legacy", {}).get(KEY)
        except tomllib.TOMLDecodeError:
            continue
        if isinstance(value, int) and not isinstance(value, bool):
            out.append((sha[:12], value))
    return sorted(out, key=lambda x: x[1])


def run(ctx):
    budget = ctx.budgets().get("legacy", {}).get(KEY)
    if not isinstance(budget, int) or isinstance(budget, bool) or budget < 0:
        return [f"{BUDGETS}: legacy.{KEY} must be a non-negative integer, not {budget!r}"]
    errors = []
    base_ref = ctx.repo_head if ctx.fixture else ctx.base_ref()
    before = set(daal_include_files(Tree(ctx.repo, base_ref)))
    now = daal_include_files(WorkTree(ctx.repo))
    errors += [f"{f}: includes DAAL headers and did not at the base; new code includes no daal/ header (ADR 0004)"
               for f in now if f not in before]
    base = ctx.base_text(BUDGETS)
    try:
        base_budget = tomllib.loads(base).get("legacy", {}).get(KEY) if base else None
    except tomllib.TOMLDecodeError:
        base_budget = None
    if isinstance(base_budget, int) and budget > base_budget:
        errors.append(f"{BUDGETS}: legacy.{KEY} rose from {base_budget} to {budget}; the count may only fall")
    for where, held in _history(ctx):
        if budget > held:
            errors.append(f"{BUDGETS}: legacy.{KEY} is {budget}, above the {held} it held at {where}; "
                          "the count may only fall")
            break
    if budget > len(before):
        errors.append(f"{BUDGETS}: legacy.{KEY} is {budget}, above the {len(before)} files of the base")
    if len(now) > budget:
        errors.append(f"cpp/oneapi/dal: {len(now)} files include DAAL headers, budget {budget}")
    elif len(now) < budget:
        errors.append(f"cpp/oneapi/dal: {len(now)} files include DAAL headers; lower {BUDGETS} "
                      f"legacy.{KEY} from {budget} to {len(now)} so the count cannot rise again")
    return errors
