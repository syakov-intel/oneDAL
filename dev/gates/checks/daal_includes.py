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
budgets.toml `[legacy].daal_include_files`, a budget above the base's count or the base's budget, and a
count below the budget, which is then lowered so a later increase fails.
"""

import tomllib

from xlib.core import BUDGETS
from xlib.inventory import Tree, WorkTree, daal_include_files

KEY = "daal_include_files"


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
    if budget > len(before):
        errors.append(f"{BUDGETS}: legacy.{KEY} is {budget}, above the {len(before)} files of the base")
    if len(now) > budget:
        errors.append(f"cpp/oneapi/dal: {len(now)} files include DAAL headers, budget {budget}")
    elif len(now) < budget:
        errors.append(f"cpp/oneapi/dal: {len(now)} files include DAAL headers; lower {BUDGETS} "
                      f"legacy.{KEY} from {budget} to {len(now)} so the count cannot rise again")
    return errors
