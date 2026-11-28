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
"""Zones (E6): zone-table samples resolve to their color; zones.red and the red files of CODEOWNERS agree."""

from xlib.core import BUDGETS, CODEOWNERS, glob_match
from xlib.zone import classify, color_of, parse


def run(ctx):
    zones = ctx.budgets().get("zones", {})
    expect = zones.get("expect", {})
    if not expect:
        return [f"{BUDGETS}: no [zones.expect] samples"]
    if not ctx.exists(CODEOWNERS):
        return [f"{CODEOWNERS} is missing"]
    rules = parse(ctx.text(CODEOWNERS))
    files = ctx.files()
    red_globs = zones.get("red", [])
    red_files = [f for f in files if any(glob_match(g, f) for g in red_globs)]
    red_rules = [r for r in rules if color_of(r) == "red"]
    touched = [f for f, r in classify(red_rules, files).items() if r is not None]
    owner = classify(rules, sorted(set(expect) | set(red_files) | set(touched)))
    errors = []
    for path, want in sorted(expect.items()):
        got = color_of(owner[path])
        if got != want:
            where = owner[path].where if owner[path] else "no rule"
            errors.append(f"{path}: expected {want}, got {got} ({where})")
    for path in red_files:
        if color_of(owner[path]) != "red":
            errors.append(f"{path}: listed in zones.red but CODEOWNERS makes it {color_of(owner[path])}")
    for path in sorted(set(touched) - set(red_files)):
        if color_of(owner[path]) == "red":
            errors.append(f"{path}: red in CODEOWNERS ({owner[path].where}) but not listed in {BUDGETS} zones.red")
    return errors
