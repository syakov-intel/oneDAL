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

Read as rustc reads them, one argument per line: a `-C` option takes its last value, `--emit` and
`--crate-type` add up. The result must be CODEGEN (one codegen unit under fat LTO, panics abort),
EMIT and CRATE_TYPES exactly, no unstable `-Z` option and no `target-cpu=native`; no build file of
Make, Bazel or rust/ sets RUSTC_BOOTSTRAP, which would let a stable rustc take unstable options.
"""

ARGS = "rust/ffi/rustc.args"
CODEGEN = {"panic": "abort", "lto": "fat", "codegen-units": "1"}
EMIT = {"obj"}
CRATE_TYPES = {"staticlib"}
BUILD_FILES = ("makefile", "makefile.lst", ".bazelrc", "MODULE.bazel")
BUILD_DIRS = ("dev/make/", "dev/bazel/", "rust/")


def parse(args: list[str]) -> tuple[dict, set, set, list[str]]:
    """(last value of each -C option, --emit kinds, --crate-type values, -Z options)."""
    codegen, emit, types, unstable = {}, set(), set(), []
    i = 0
    while i < len(args):
        a = args[i]
        for flag, prefixes in (("-C", ("-C", "--codegen")), ("--emit", ("--emit",)), ("--crate-type", ("--crate-type",)),
                               ("-Z", ("-Z",))):
            p = next((p for p in prefixes if a == p or a.startswith(p + "=") or (len(p) == 2 and a.startswith(p))), None)
            if p is None:
                continue
            if a == p:
                value, i = (args[i + 1] if i + 1 < len(args) else ""), i + 1
            else:
                value = a[len(p):].removeprefix("=")
            if flag == "-C":
                key, _, val = value.partition("=")
                codegen[key] = val
            elif flag == "--emit":
                emit |= {v.split("=", 1)[0] for v in value.split(",") if v}
            elif flag == "--crate-type":
                types |= {v for v in value.split(",") if v}
            else:
                unstable.append(value)
            break
        i += 1
    return codegen, emit, types, unstable


def run(ctx):
    if not ctx.exists(ARGS):
        return [f"{ARGS} is missing"]
    codegen, emit, types, unstable = parse([a.strip() for a in ctx.text(ARGS).splitlines() if a.strip()])
    errors = [f"{ARGS}: -C {k} is {codegen.get(k, 'unset')!r}, not {v!r}" for k, v in CODEGEN.items()
              if codegen.get(k) != v]
    if emit != EMIT:
        errors.append(f"{ARGS}: --emit gives {sorted(emit)}, not {sorted(EMIT)}")
    if types != CRATE_TYPES:
        errors.append(f"{ARGS}: --crate-type gives {sorted(types)}, not {sorted(CRATE_TYPES)}")
    errors += [f"{ARGS}: -Z {z} is unstable" for z in unstable]
    if codegen.get("target-cpu") == "native":
        errors.append(f"{ARGS}: -C target-cpu=native builds for the build host")
    for f in ctx.files():
        if (f in BUILD_FILES or f.startswith(BUILD_DIRS)) and "RUSTC_BOOTSTRAP" in ctx.text(f):
            errors.append(f"{f}: sets RUSTC_BOOTSTRAP")
    return errors
