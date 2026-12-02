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
`rust/kernels/<algo>/src/lib.rs` forbids unsafe code with `#![forbid(unsafe_code)]` (rust/AGENTS.md).
"""

import re

UNSAFE_DIRS = ("rust/ffi/", "rust/isa/")
KERNEL_ROOT = re.compile(r"rust/kernels/[^/]+/src/lib\.rs")
KEYWORD = re.compile(r"\bunsafe\b")


def split(text: str) -> list[tuple[str, str]]:
    """(code, comment) of each line: block comments nest, as in Rust; string literals (raw ones too) and
    character literals become spaces in the code."""
    out, code, comment = [], [], []
    i, depth, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        if c == "\n":
            out.append(("".join(code), "".join(comment)))
            code, comment = [], []
            i += 1
        elif depth:
            if text.startswith("/*", i):
                depth, i = depth + 1, i + 2
            elif text.startswith("*/", i):
                depth, i = depth - 1, i + 2
            else:
                comment.append(c)
                i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            comment.append(text[i:j])
            i = j
        elif text.startswith("/*", i):
            depth, i = 1, i + 2
        elif m := re.match(r'b?r(#*)"', text[i:]) if c in "br" and (i == 0 or not text[i - 1].isalnum()) else None:
            end = text.find('"' + m.group(1), i + m.end())
            j = n if end < 0 else end + 1 + len(m.group(1))
            code.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            code.append(re.sub(r"[^\n]", " ", text[i:j + 1]))
            i = j + 1
        elif m := re.match(r"'(\\.[^']*|[^\\'])'", text[i:]) if c == "'" else None:
            code.append(" " * m.end())
            i += m.end()
        else:
            code.append(c)
            i += 1
    out.append(("".join(code), "".join(comment)))
    return out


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
    if KERNEL_ROOT.fullmatch(path) and not any(re.search(r"#!\[forbid\(unsafe_code\)\]", c) for c, _ in lines):
        out.append(f"{path}: a kernel crate root needs #![forbid(unsafe_code)]")
    return out


def run(ctx):
    errors = []
    for f in ctx.files():
        if f.endswith(".rs"):
            errors += problems(f, ctx.text(f))
    return errors
