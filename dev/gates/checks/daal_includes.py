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
"""DAAL includes (T0): the cpp/oneapi/dal files that include DAAL headers may only fall (ADR 0004).

The count is the reuse inventory's metric (`daal_include_files`, xlib/inventory.py) over the work tree;
its budget is budgets.toml `[legacy].daal_include_files`, which may not exceed the base's and is lowered
when the count falls, so a later increase fails.
"""

import tomllib

from xlib.core import BUDGETS
from xlib.inventory import WorkTree, daal_include_files

KEY = "daal_include_files"


def run(ctx):
    budget = ctx.budgets().get("legacy", {}).get(KEY)
    if not isinstance(budget, int) or isinstance(budget, bool) or budget < 0:
        return [f"{BUDGETS}: legacy.{KEY} must be a non-negative integer, not {budget!r}"]
    errors = []
    base = ctx.base_text(BUDGETS)
    try:
        before = tomllib.loads(base).get("legacy", {}).get(KEY) if base else None
    except tomllib.TOMLDecodeError:
        before = None
    if isinstance(before, int) and budget > before:
        errors.append(f"{BUDGETS}: legacy.{KEY} rose from {before} to {budget}; the count may only fall")
    files = daal_include_files(WorkTree(ctx.repo))
    if len(files) > budget:
        errors.append(f"cpp/oneapi/dal: {len(files)} files include DAAL headers, budget {budget}; "
                      "new code includes no daal/ header (ADR 0004)")
    elif len(files) < budget:
        errors.append(f"cpp/oneapi/dal: {len(files)} files include DAAL headers; lower {BUDGETS} "
                      f"legacy.{KEY} from {budget} to {len(files)} so the count cannot rise again")
    return errors
