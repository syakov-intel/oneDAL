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
"""Rust dependencies (T1): no crate but core and no native library, beyond ALLOWED (empty, ADR 0002).

rustc runs without Cargo, so a dependency can enter only as a Cargo manifest's dependency table, an
`extern crate` or an attribute holding `link(...)` in the code of a source under rust/ (comments
and literals removed, xlib/rustsrc.py), an `--extern`, `-L` or `-l` argument in a
`rust/**/rustc.args`, or std itself, which every crate root (`rust/{ffi,isa,kernels/<algo>}/src/lib.rs`)
keeps out with `#![no_std]` among the inner attributes that open it. Adding a crate needs an ADR that also adds it to ALLOWED, naming that ADR.
"""

import re
import tomllib

from xlib.rustsrc import attributes, code, crate_attributes

ALLOWED: dict[str, str] = {}  # crate -> the ADR that admits it
BUILTIN = {"core"}
DEP_TABLES = ("dependencies", "dev-dependencies", "build-dependencies")
LINK_ARG = re.compile(r"--extern\b|-L|-l")
CRATE_ROOT = re.compile(r"rust/(ffi|isa|kernels/[^/]+)/src/lib\.rs")
# Over the code with comments and literals removed, so a declaration split by either still counts.
EXTERN_CRATE = re.compile(r"\bextern\s+crate\s+([A-Za-z_][A-Za-z0-9_]*)")
# `link(...)` inside an attribute, `cfg_attr` included: a native library, whatever its arguments.
LINK_ATTR = re.compile(r"\blink\s*\(")


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _manifest(path: str, text: str) -> list[str]:
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return [f"{path}: not TOML ({e})"]
    tables = [doc.get(t, {}) for t in DEP_TABLES]
    tables += [v.get(t, {}) for v in doc.get("target", {}).values() if isinstance(v, dict) for t in DEP_TABLES]
    return [f"{path}: depends on crate {name}, not in ALLOWED" for t in tables for name in t if name not in ALLOWED]


def run(ctx):
    errors = []
    for f in ctx.files():
        if f.endswith("Cargo.toml"):
            errors += _manifest(f, ctx.text(f))
        elif f.startswith("rust/") and f.endswith(".rs"):
            text = code(ctx.text(f))
            if CRATE_ROOT.fullmatch(f) and "no_std" not in crate_attributes(text):
                errors.append(f"{f}: a crate root without #![no_std] among its opening attributes depends on std")
            for m in EXTERN_CRATE.finditer(text):
                if m.group(1) not in BUILTIN | set(ALLOWED):
                    errors.append(f"{f}:{_line(text, m.start())}: extern crate {m.group(1)}, not in ALLOWED")
            errors += [f"{f}:{_line(text, at)}: #[link] adds a native library" for at, body in attributes(text)
                       if LINK_ATTR.search(body)]
        elif f.startswith("rust/") and f.endswith("/rustc.args"):
            for k, arg in enumerate(ctx.text(f).splitlines(), 1):
                if LINK_ARG.match(arg.strip()):
                    errors.append(f"{f}:{k}: {arg.strip()} adds a crate or a library")
    return errors
