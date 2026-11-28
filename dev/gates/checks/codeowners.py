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
"""CODEOWNERS (E6): every rule has owners and one color; no new path is unowned."""

import re

from xlib.core import CODEOWNERS
from xlib.zone import COLORS, classify, parse

OWNER = re.compile(r"^(@[A-Za-z0-9][A-Za-z0-9-]*(/[A-Za-z0-9._-]+)?|[^@\s]+@[^@\s]+\.[^@\s]+)$")


def run(ctx):
    if not ctx.exists(CODEOWNERS):
        return [f"{CODEOWNERS} is missing"]
    rules = parse(ctx.text(CODEOWNERS))
    errors = []
    for r in rules:
        if r.pattern.startswith("!") or any(c in r.pattern for c in "[]\\"):
            errors.append(f"{r.where}: GitHub CODEOWNERS does not support '!', '[ ]' or '\\' in patterns")
        if not r.owners:
            errors.append(f"{r.where}: no owners")
        errors += [f"{r.where}: bad owner {o!r}" for o in r.owners if not OWNER.match(o)]
        comment = [t for t in r.text.split()[1:] if t.startswith("#")]
        if r.color not in COLORS or comment != [f"#{r.color}"] or r.text.split()[-1] != comment[0]:
            errors.append(f"{r.where}: must end with one of {', '.join('#' + c for c in COLORS)}")
    added = [p for s, p in ctx.changes() if s == "A"]
    for path, rule in sorted(classify(rules, added).items()):
        if rule is None:
            errors.append(f"{path}: new path has no CODEOWNERS rule")
    return errors
