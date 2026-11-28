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
"""Links (E3): relative links and @imports resolve; every `x <verb>` named in docs exists."""

import posixpath
import re

from xlib.core import BUDGETS, VERBS, glob_match

LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
IMPORT = re.compile(r"^@(\S+)\s*$", re.M)
VERB = re.compile(r"`(?:python3? )?(?:dev/gates/)?x ([a-z][a-z-]*)\b")
FENCE = re.compile(r"^```.*?^```", re.M | re.S)


def run(ctx):
    scope = ctx.budgets().get("docs", {}).get("links", [])
    if not scope:
        return [f"{BUDGETS}: no [docs].links scope"]
    errors = []
    for f in [f for f in ctx.files() if any(glob_match(g, f) for g in scope)]:
        text = ctx.text(f)
        here = posixpath.dirname(f)
        prose = FENCE.sub("", text)
        targets = [(m.group(1), "link") for m in LINK.finditer(prose)] + [(m.group(1), "import") for m in IMPORT.finditer(text)]
        for target, kind in targets:
            if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
                continue
            path = target.split("#", 1)[0]
            full = posixpath.normpath(path[1:] if path.startswith("/") else posixpath.join(here, path))
            if full.startswith("..") or not ctx.exists(full):
                errors.append(f"{f}: {kind} {target} does not resolve")
        for verb in VERB.findall(text):
            if verb not in VERBS:
                errors.append(f"{f}: `x {verb}` is not a verb of dev/gates/x ({', '.join(VERBS)})")
    return errors
