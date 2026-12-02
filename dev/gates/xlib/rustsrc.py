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
"""Rust source split into code and comments, and the attributes of the code, for the checks that read
Rust (rust_unsafe, rust_deps)."""

from __future__ import annotations

import re

# Raw strings, plain, byte and C ones (r"", br"", cr""), with any number of #.
_RAW = re.compile(r'[bc]?r(#*)"')
_CHAR = re.compile(r"'(\\.[^']*|[^\\'])'")
_ATTR = re.compile(r"#\s*(!?)\s*\[")


def split(text: str) -> list[tuple[str, str]]:
    """(code, comment) of each line. A comment is whitespace in the code, as for rustc: a block comment
    (they nest) becomes one space; string literals (any prefix, raw or not) and character literals
    become spaces, line breaks inside them kept."""
    out: list[tuple[str, str]] = []
    code: list[str] = []
    comment: list[str] = []

    def newline():
        out.append(("".join(code), "".join(comment)))
        code.clear()
        comment.clear()

    def blank(span: str):
        for ch in span:
            newline() if ch == "\n" else code.append(" ")

    i, depth, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        word = i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_")
        raw = _RAW.match(text, i) if c in "bcr" and not word else None
        char = _CHAR.match(text, i) if c == "'" else None
        if c == "\n":
            newline()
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
            code.append(" ")
            depth, i = 1, i + 2
        elif raw:
            end = text.find('"' + raw.group(1), raw.end())
            j = n if end < 0 else end + 1 + len(raw.group(1))
            blank(text[i:j])
            i = j
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            blank(text[i:j + 1])
            i = j + 1
        elif char:
            blank(char.group(0))
            i = char.end()
        else:
            code.append(c)
            i += 1
    newline()
    return out


def code(text: str) -> str:
    """The code of text, comments and literals removed, one line per source line."""
    return "\n".join(c for c, _ in split(text))


def _closing(code_: str, start: int) -> int:
    """The offset after the `]` that closes the `[` before start."""
    depth, j = 1, start
    while j < len(code_) and depth:
        depth += {"[": 1, "]": -1}.get(code_[j], 0)
        j += 1
    return j


def attributes(code_: str) -> list[tuple[int, str]]:
    """(offset, content) of every attribute, `#[...]` or `#![...]`, of code, its brackets matched."""
    out = []
    for m in _ATTR.finditer(code_):
        j = _closing(code_, m.end())
        out.append((m.start(), code_[m.end():j - 1]))
    return out


def _top_level(s: str) -> list[str]:
    """s split at the commas outside any brackets."""
    parts, depth, cur = [], 0, []
    for ch in s:
        depth += 1 if ch in "([{" else -1 if ch in ")]}" else 0
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    return [p.strip() for p in parts + ["".join(cur)] if p.strip()]


def attribute_paths(content: str) -> list[str]:
    """The path of an attribute, `link` for `link(name = "m")`, and for `cfg_attr(<predicate>, ...)` or
    `unsafe(...)` the paths of the attributes they apply; `doc = stringify!(link(x))` is `doc` alone."""
    m = re.match(r"\s*((?:r#)?[A-Za-z_]\w*(?:\s*::\s*(?:r#)?[A-Za-z_]\w*)*)\s*", content)
    if not m:
        return []
    # A raw identifier, r#link, names the same attribute as link.
    path, rest = re.sub(r"\s+|r#", "", m.group(1)), content[m.end():].strip()
    if path in ("cfg_attr", "unsafe") and rest.startswith("(") and rest.endswith(")"):
        applied = _top_level(rest[1:-1])[1 if path == "cfg_attr" else 0:]
        return [p for a in applied for p in attribute_paths(a)]
    return [path]


def crate_attributes(code_: str) -> list[str]:
    """The contents, whitespace removed, of the inner attributes that open a crate root before its
    first item: the attributes of the crate itself."""
    out, i = [], 0
    while m := re.compile(r"\s*#\s*!\s*\[").match(code_, i):
        j = _closing(code_, m.end())
        out.append(re.sub(r"\s+", "", code_[m.end():j - 1]))
        i = j
    return out
