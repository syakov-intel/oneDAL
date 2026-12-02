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
"""rustc arguments (T1): rust/ffi/rustc.args, which Make and Bazel both pass, keeps the link model of ADR 0005.

It holds REQUIRED (one object, all of core inlined or internalized by fat LTO in one codegen unit;
panics abort), no unstable `-Z` option and no `target-cpu=native`; no build file of Make, Bazel or
rust/ sets RUSTC_BOOTSTRAP, which would let a stable rustc take unstable options.
"""

ARGS = "rust/ffi/rustc.args"
REQUIRED = ("--crate-type=staticlib", "--emit=obj", "-Cpanic=abort", "-Clto=fat", "-Ccodegen-units=1")
BUILD_FILES = ("makefile", "makefile.lst", ".bazelrc", "MODULE.bazel")
BUILD_DIRS = ("dev/make/", "dev/bazel/", "rust/")


def run(ctx):
    if not ctx.exists(ARGS):
        return [f"{ARGS} is missing"]
    args = [a.strip() for a in ctx.text(ARGS).splitlines() if a.strip()]
    errors = [f"{ARGS}: no {r}" for r in REQUIRED if r not in args]
    for a in args:
        if a.startswith("-Z"):
            errors.append(f"{ARGS}: {a} is unstable")
        if "target-cpu=native" in a:
            errors.append(f"{ARGS}: {a} builds for the build host")
    for f in ctx.files():
        if (f in BUILD_FILES or f.startswith(BUILD_DIRS)) and "RUSTC_BOOTSTRAP" in ctx.text(f):
            errors.append(f"{f}: sets RUSTC_BOOTSTRAP")
    return errors
