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
"""Rust source split into code and comments, for the checks that read Rust (rust_unsafe, rust_deps)."""

from __future__ import annotations

import re

_RAW = re.compile(r'b?r(#*)"')
_CHAR = re.compile(r"'(\\.[^']*|[^\\'])'")


def split(text: str) -> list[tuple[str, str]]:
    """(code, comment) of each line. Block comments nest, as in Rust; string literals (raw and byte ones
    too) and character literals become spaces in the code, line breaks inside them kept."""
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
        raw = _RAW.match(text, i) if c in "br" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")) else None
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
