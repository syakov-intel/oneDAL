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
"""Spec evidence (E5): every spec property links runnable evidence or is pending on a named tracer."""

from xlib.spec import specs, validate


def run(ctx):
    found = specs(ctx)
    if not found:
        return ["no dev/formal/<algo>/spec.md found"]
    errors = []
    for rel in found:
        errors += validate(ctx, rel)
    return errors
