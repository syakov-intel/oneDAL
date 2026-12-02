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

rustc reads one argument per line. Each must have one of the forms FORMS, so that no other option
(a clustered short one such as `-vCpanic=unwind` included) can change what the build does; a `-C`
option takes its last value, `--emit` and `--crate-type` add up. The result must be CODEGEN (one
codegen unit under fat LTO, panics abort), EMIT and CRATE_TYPES exactly, without `target-cpu=native`;
no build file of Make, Bazel or rust/ sets RUSTC_BOOTSTRAP, which would let rustc take unstable options.
"""

import re

ARGS = "rust/ffi/rustc.args"
FORMS = re.compile(r"--(edition|crate-name|crate-type|emit)=([A-Za-z0-9_,=.-]+)|-C([a-z0-9-]+)=([A-Za-z0-9_.-]+)")
CODEGEN = {"panic": "abort", "lto": "fat", "codegen-units": "1"}
EMIT = {"obj"}
CRATE_TYPES = {"staticlib"}
BUILD_FILES = ("makefile", "makefile.lst", ".bazelrc", "MODULE.bazel")
BUILD_DIRS = ("dev/make/", "dev/bazel/", "rust/")


def run(ctx):
    if not ctx.exists(ARGS):
        return [f"{ARGS} is missing"]
    errors, codegen, emit, types = [], {}, set(), set()
    for k, a in enumerate(ctx.text(ARGS).splitlines(), 1):
        m = FORMS.fullmatch(a)
        if not m:
            errors.append(f"{ARGS}:{k}: {a!r} is not --edition=, --crate-name=, --crate-type=, --emit= or -C<key>=<value>")
        elif m.group(3):
            codegen[m.group(3)] = m.group(4)
        elif m.group(1) == "emit":
            emit |= {v.split("=", 1)[0] for v in m.group(2).split(",")}
        elif m.group(1) == "crate-type":
            types |= set(m.group(2).split(","))
    errors += [f"{ARGS}: -C {k} is {codegen.get(k, 'unset')!r}, not {v!r}" for k, v in CODEGEN.items()
               if codegen.get(k) != v]
    if emit != EMIT:
        errors.append(f"{ARGS}: --emit gives {sorted(emit)}, not {sorted(EMIT)}")
    if types != CRATE_TYPES:
        errors.append(f"{ARGS}: --crate-type gives {sorted(types)}, not {sorted(CRATE_TYPES)}")
    if codegen.get("target-cpu") == "native":
        errors.append(f"{ARGS}: -C target-cpu=native builds for the build host")
    for f in ctx.files():
        if (f in BUILD_FILES or f.startswith(BUILD_DIRS)) and "RUSTC_BOOTSTRAP" in ctx.text(f):
            errors.append(f"{f}: sets RUSTC_BOOTSTRAP")
    return errors
