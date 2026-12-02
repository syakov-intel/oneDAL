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
"""Rust lints (T1): clippy-driver on the build's rustc command, every rustc and clippy warning an error.

x build --rust runs `clippy-driver <rust/ffi/rustc.args> -D warnings` on rust/ffi/src/lib.rs with the
pinned toolchain before building and fails on a run that did not start, a nonzero exit, an error or
a warning (xlib/t1.py lint_cmd, tool_problems); a fixture case replays a run from inputs.toml.
"""

import tomllib

from xlib import t1

# The pinned clippy runs only where the Rust toolchain is; a fixture case records a run.
TREE_CHECK = False
RUNS_IN = "x build --rust, on a host with the pinned Rust"


def run(ctx):
    if not ctx.fixture:
        return []
    run_ = tomllib.loads((ctx.case / "inputs.toml").read_text(encoding="utf-8"))
    return t1.tool_problems("clippy-driver", run_.get("exit_code"), run_.get("output", ""))
