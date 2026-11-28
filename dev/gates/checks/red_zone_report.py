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
"""Red-zone report (E6): every changed would-be-red file has a current reason; `x zone --report` lists it."""

from xlib.zone import red_changes, render_report


def run(ctx):
    items = red_changes(ctx)
    report = render_report(ctx, items)
    errors = [f"{c.path}: {c.problem}" for c in items if c.problem]
    errors += [f"{c.path}: the report shows no old or new value for this change" for c in items if c.status in "AMD" and not c.values]
    errors += [f"{c.path}: missing from the rendered report" for c in items if f"{c.path} [" not in report]
    return errors
