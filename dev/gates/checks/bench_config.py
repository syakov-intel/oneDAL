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
"""Bench config (T0): dev/gates/bench/covariance.toml meets the schema x bench loads it with.

Every table and key of the schema present and no other; protocol numbers of their type and range
(nan, booleans and strings refused); shapes, ISAs, dtypes, options and pinned thread counts the grid
uses defined, shape and ISA names fit for cell names; [pending] ISAs of the grid and [reported]
classes (thread counts of the grid, optionally narrowed by shapes) with a reason, and at least one
measured cell gated (xlib/bench.py, config_problems). x bench runs nothing with a config this check fails.
"""

import tomllib

from xlib.bench import CONFIG, config_problems


def run(ctx):
    if not ctx.exists(CONFIG):
        return [f"{CONFIG} is missing"]
    try:
        cfg = tomllib.loads(ctx.text(CONFIG))
    except tomllib.TOMLDecodeError as e:
        return [f"{CONFIG}: {e}"]
    return config_problems(cfg)
