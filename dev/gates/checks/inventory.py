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
"""Reuse inventory (E4): the committed inventory equals a fresh run of the generator at the pin."""

import difflib

from xlib.inventory import OUTPUT, generate


def run(ctx):
    if not ctx.exists(OUTPUT):
        return [f"{OUTPUT} is missing; run python dev/gates/tools/reuse_inventory.py --write"]
    fresh = generate(ctx.repo, ctx.pin_sha())
    committed = ctx.text(OUTPUT)
    if committed.rstrip("\n") == fresh.rstrip("\n"):
        return []
    diff = list(difflib.unified_diff(committed.splitlines(), fresh.splitlines(), "committed", "fresh", lineterm="", n=0))
    return [f"{OUTPUT} differs from a fresh run; run python dev/gates/tools/reuse_inventory.py --write"] + diff[2:12]
