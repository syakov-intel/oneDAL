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
"""Rust `unsafe` (T1): each `unsafe` has a `// SAFETY:` comment; under rust/ only ffi/ and isa/ hold one.

A line holds `unsafe` when the keyword is in its code: comments, string literals and character
literals do not count. Its SAFETY comment is on the same line or in the run of `//` lines right above
it (an `unsafe` block, function, impl, extern block or attribute alike). Every
`rust/kernels/<algo>/src/lib.rs` forbids unsafe code: `#![forbid(unsafe_code)]`, or `unsafe_code` in
another `forbid`, among the inner attributes that open it (rust/AGENTS.md).
"""

import re

from xlib.rustsrc import crate_attributes, split

UNSAFE_DIRS = ("rust/ffi/", "rust/isa/")
KERNEL_ROOT = re.compile(r"rust/kernels/[^/]+/src/lib\.rs")
KEYWORD = re.compile(r"\bunsafe\b")


def problems(path: str, text: str) -> list[str]:
    lines = split(text)
    out = []
    for k, (code, comment) in enumerate(lines):
        if not KEYWORD.search(code):
            continue
        if path.startswith("rust/") and not path.startswith(UNSAFE_DIRS):
            out.append(f"{path}:{k + 1}: unsafe outside {' and '.join(UNSAFE_DIRS)}")
        above, j = [comment], k - 1
        while j >= 0 and not lines[j][0].strip() and lines[j][1].strip():
            above.append(lines[j][1])
            j -= 1
        if not any("SAFETY:" in c for c in above):
            out.append(f"{path}:{k + 1}: unsafe without a // SAFETY: comment on its line or right above it")
    forbidden = [a[len("forbid("):-1].split(",") for a in crate_attributes("\n".join(c for c, _ in lines))
                 if a.startswith("forbid(") and a.endswith(")")]
    if KERNEL_ROOT.fullmatch(path) and not any("unsafe_code" in lints for lints in forbidden):
        out.append(f"{path}: a kernel crate root needs #![forbid(unsafe_code)]")
    return out


def run(ctx):
    errors = []
    for f in ctx.files():
        if f.endswith(".rs"):
            errors += problems(f, ctx.text(f))
    return errors
