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
"""Budgets (E3; status T0): mode is set, red paths are listed, stage budgets are numbers, "n/a" or "unset" until frozen.

Each stage and gate G table has a status: "unset" (no number yet), "proposed" (numbers pending owner
approval; gates use and report them as proposed) or "frozen" (frozen = true, no value unset but a
stage's accuracy_rel_tol listed in `deferred`, in bring-up mode only; T4a sets it). A number has its
kind: perf_repetitions a positive integer, perf_confidence in (0, 1), extra_* a non-negative integer,
any other value at least 0.
"""

from xlib.core import BUDGETS
from xlib.stats import number

MODES = ("bring-up", "enforced")
STAGES = ("S1", "S2", "S3", "S4")
UNSET = "unset"
NA = "n/a"
STATUSES = ("unset", "proposed", "frozen")
META = ("frozen", "status", "deferred")
DEFERRABLE = ("accuracy_rel_tol",)  # set per dtype at T4a


def _kind(key: str, v) -> str | None:
    """What a number under key must be, if v is not one."""
    count = isinstance(v, int) and not isinstance(v, bool)
    if key == "perf_repetitions" and not (count and v > 0):
        return "a positive integer"
    if key == "perf_confidence" and not 0 < v < 1:
        return "a number between 0 and 1"
    if key.startswith("extra_") and not (count and v >= 0):
        return "a non-negative integer"
    if v < 0:
        return "at least 0"
    return None


def run(ctx):
    if not ctx.exists(BUDGETS):
        return [f"{BUDGETS} is missing"]
    b = ctx.budgets()
    errors = []
    if b.get("mode") not in MODES:
        errors.append(f"{BUDGETS}: mode must be one of {MODES}, not {b.get('mode')!r}")
    red = b.get("zones", {}).get("red", [])
    if not red or not all(isinstance(p, str) and p for p in red):
        errors.append(f"{BUDGETS}: zones.red must list the would-be-red paths")
    stages = b.get("stages", {})
    tables = [(f"stages.{s}", stages.get(s)) for s in STAGES] + [("gate_g", b.get("gate_g"))]
    keys = None
    for name, st in tables:
        if not isinstance(st, dict):
            errors.append(f"{BUDGETS}: [{name}] is missing")
            continue
        frozen = st.get("frozen")
        if not isinstance(frozen, bool):
            errors.append(f"{BUDGETS}: {name}.frozen must be true or false")
        status = st.get("status")
        values = {k: v for k, v in st.items() if k not in META}
        deferred = st.get("deferred", [])
        if not (isinstance(deferred, list) and all(k in values and values[k] == UNSET for k in deferred)):
            errors.append(f"{BUDGETS}: {name}.deferred must list keys of the table that are \"{UNSET}\", not {deferred!r}")
            deferred = []
        late = [k for k in deferred if k not in DEFERRABLE or not name.startswith("stages.") or b.get("mode") == "enforced"]
        if late:
            errors.append(f"{BUDGETS}: {name} defers {', '.join(late)}: only a stage's {', '.join(DEFERRABLE)}, "
                          "and only in bring-up mode, waits for a later tracer")
            deferred = [k for k in deferred if k not in late]
        numbers = sorted(k for k, v in values.items() if v not in (UNSET, NA))
        if status not in STATUSES:
            errors.append(f"{BUDGETS}: {name}.status must be one of {STATUSES}, not {status!r}")
        elif (status == "frozen") != (frozen is True):
            errors.append(f"{BUDGETS}: {name}.status is {status!r} but frozen is {frozen}")
        elif status == "unset" and numbers:
            errors.append(f"{BUDGETS}: {name}.status is \"unset\" but {', '.join(numbers)} hold numbers; "
                          f"mark the table \"proposed\"")
        elif status == "proposed" and not numbers:
            errors.append(f"{BUDGETS}: {name}.status is \"proposed\" but no value is a number")
        if not values:
            errors.append(f"{BUDGETS}: [{name}] has no budgets")
        if name.startswith("stages."):
            if keys is None:
                keys = set(values)
            elif set(values) != keys:
                errors.append(f"{BUDGETS}: {name} keys differ from stages.{STAGES[0]}: {sorted(set(values) ^ keys)}")
        for k, v in values.items():
            if v == UNSET:
                if frozen and k not in deferred:
                    errors.append(f"{BUDGETS}: {name}.{k} is unset in a frozen table")
            elif v != NA and not number(v):
                errors.append(f"{BUDGETS}: {name}.{k} must be a finite number, \"{UNSET}\" or \"{NA}\", not {v!r}")
            elif v != NA and (kind := _kind(k, v)):
                errors.append(f"{BUDGETS}: {name}.{k} must be {kind}, not {v!r}")
    if b.get("mode") == "enforced" and not all(isinstance(st, dict) and st.get("frozen") for _, st in tables):
        errors.append(f"{BUDGETS}: enforced mode needs every stage budget and gate G threshold frozen")
    return errors
