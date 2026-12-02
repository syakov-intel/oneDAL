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
"""Library facts of a release tree as binutils report them, the T0 baseline of them, and the comparison.

Per shared library: the full export list (every defined dynamic symbol with GLOBAL, WEAK or UNIQUE
binding and DEFAULT or PROTECTED visibility, `daal::...::internal` included; plan B3, ADR 0004),
SONAME, DT_NEEDED, RUNPATH and RPATH, version definitions and needs, whether DWARF is present and
the .comment strings (the compilers that built it). Per static library: the count and sha256 of its
defined global symbols (`nm`), all of which a static link can bind. Per library: file bytes and
sha256, and the normalized size, `size -B -t` text + data + bss: the bytes of the allocated
sections, without symbol tables, debug info, .comment or ELF and archive headers.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from .core import GateError
from .measure import capture
from .stats import number

MAKE_LIBDIR = "__release_lnx/daal/latest/lib/intel64"
BAZEL_LIBDIR = "bazel-bin/release/daal/latest/lib/intel64"
BASELINE = "dev/gates/baselines/T0.json"
BASELINE_DIR = "dev/gates/baselines/T0"
EXPORT_BINDS = ("GLOBAL", "WEAK", "UNIQUE")
EXPORT_VIS = ("DEFAULT", "PROTECTED")
SHOWN = 5


def parse_dyn_syms(text: str) -> list[str]:
    """Export list from `readelf --dyn-syms -W`: sorted `name type bind vis` lines, with the size for
    OBJECT and TLS symbols (part of their ABI); name keeps a version suffix (@ or @@)."""
    out = set()
    for line in text.splitlines():
        f = line.split()
        if len(f) < 8 or not re.fullmatch(r"\d+:", f[0]):
            continue
        _, _, size, typ, bind, vis, ndx, name = f[:8]
        if ndx == "UND" or bind not in EXPORT_BINDS or vis not in EXPORT_VIS:
            continue
        extra = ""
        if typ in ("OBJECT", "TLS"):
            extra = f" {int(size, 16) if size.lower().startswith('0x') else int(size)}"
        out.add(f"{name} {typ} {bind} {vis}{extra}")
    return sorted(out)


def parse_nm_archive(text: str) -> list[str]:
    """Defined global symbols of an archive from `nm -g --defined-only --format=posix`: sorted unique
    `name type` lines; member headers (`lib.a[member.o]:`) are skipped. Static linking resolves hidden
    symbols too, so visibility does not matter here."""
    out = set()
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 2 and not line.rstrip().endswith(":"):
            out.add(f"{f[0]} {f[1]}")
    return sorted(out)


def parse_dynamic(text: str) -> dict:
    """SONAME, NEEDED, RUNPATH and RPATH from `readelf -d -W`, in file order."""
    out: dict = {"soname": None, "needed": [], "runpath": [], "rpath": []}
    for tag, value in re.findall(r"\((NEEDED|SONAME|RUNPATH|RPATH)\)\s+[^\[]*\[([^\]]*)\]", text):
        if tag == "SONAME":
            out["soname"] = value
        else:
            out[tag.lower()].append(value)
    return out


def parse_versions(text: str) -> dict:
    """Version definitions (`name flags`) and needs (`file: name`) from `readelf -V -W`."""
    defs, needs, section, current = [], [], None, None
    for line in text.splitlines():
        if line.startswith("Version definition section"):
            section = "d"
        elif line.startswith("Version needs section"):
            section = "r"
        elif line.startswith("Version symbols section"):
            section = None
        elif section == "d" and (m := re.search(r"Flags:\s*(\S+)\s+Index:\s*\d+\s+Cnt:\s*\d+\s+Name:\s*(\S+)", line)):
            defs.append(f"{m.group(2)} {m.group(1)}")
        elif section == "r" and (m := re.search(r"File:\s*(\S+)", line)):
            current = m.group(1)
        elif section == "r" and (m := re.search(r"Name:\s*(\S+)", line)):
            needs.append(f"{current}: {m.group(1)}")
    return {"version_defs": defs, "version_needs": sorted(needs)}


def parse_size(text: str) -> dict | None:
    """text, data, bss and their sum from the (TOTALS) row of `size -B -t`."""
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 6 and f[-1] == "(TOTALS)" and all(x.isdigit() for x in f[:4]):
            return {"text": int(f[0]), "data": int(f[1]), "bss": int(f[2]), "normalized_bytes": int(f[3])}
    return None


def parse_comment(text: str) -> list[str]:
    """Distinct strings of `readelf -p .comment`."""
    return sorted({m.strip() for m in re.findall(r"^\s*\[\s*[0-9a-f]+\]\s+(.*)$", text, re.M)})


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_lines(lines: list[str]) -> str:
    return hashlib.sha256("".join(f"{x}\n" for x in lines).encode("utf-8")).hexdigest()


def _tool(cmd: list[str]) -> str:
    code, out = capture(cmd)
    if code != 0:
        raise GateError(f"{' '.join(cmd)} exited {code}: {out.strip()[:300]}")
    return out


def describe(libdir: Path) -> tuple[dict, dict[str, list[str]], dict[str, list[str]]]:
    """(tree facts, export lists, archive symbol lists) of the libraries in libdir: regular files lib*.so.*
    and lib*.a; symlinks are recorded as name -> target."""
    tree: dict = {"links": {}, "shared": {}, "static": {}}
    exports: dict[str, list[str]] = {}
    archives: dict[str, list[str]] = {}
    for p in sorted(libdir.iterdir()):
        if not p.name.startswith("lib"):
            continue
        if p.is_symlink():
            tree["links"][p.name] = os.readlink(p)
            continue
        common = {"file_bytes": p.stat().st_size, "file_sha256": sha256_file(p)}
        size = parse_size(_tool(["size", "-B", "-t", str(p)]))
        if size is None:
            raise GateError(f"size -B -t {p}: no (TOTALS) row")
        if ".so" in p.name:
            syms = parse_dyn_syms(_tool(["readelf", "--dyn-syms", "-W", str(p)]))
            sections = _tool(["readelf", "-S", "-W", str(p)])
            code, comment = capture(["readelf", "-p", ".comment", str(p)])
            exports[p.name] = syms
            tree["shared"][p.name] = {
                **parse_dynamic(_tool(["readelf", "-d", "-W", str(p)])),
                **parse_versions(_tool(["readelf", "-V", "-W", str(p)])),
                "export_count": len(syms), "exports_sha256": sha256_lines(syms),
                "dwarf": ".debug_info" in sections, "comment": parse_comment(comment) if code == 0 else [],
                **common, **size,
            }
        elif p.name.endswith(".a"):
            members = [m for m in _tool(["ar", "t", str(p)]).splitlines() if m.strip()]
            syms = parse_nm_archive(_tool(["nm", "-g", "--defined-only", "--format=posix", str(p)]))
            archives[p.name] = syms
            tree["static"][p.name] = {**common, **size, "members": len(members), "global_symbols": len(syms),
                                      "global_symbols_sha256": sha256_lines(syms)}
    return tree, exports, archives


def _diff_lines(label: str, old: list[str], new: list[str]) -> list[str]:
    gone, added = sorted(set(old) - set(new)), sorted(set(new) - set(old))
    if not gone and not added:
        return []
    msg = [f"{label}: {len(gone)} removed, {len(added)} added"]
    msg += [f"  - {x}" for x in gone[:SHOWN]] + ([f"  ... {len(gone) - SHOWN} more removed"] if len(gone) > SHOWN else [])
    msg += [f"  + {x}" for x in added[:SHOWN]] + ([f"  ... {len(added) - SHOWN} more added"] if len(added) > SHOWN else [])
    return msg


def static_delta(name: str, base: dict, symbols: list[str] | None, added: list[str]) -> list[str]:
    """An archive's defined global symbols are the baseline's plus exactly `added` (`name type` lines)."""
    if symbols is None:
        return [f"{name}: no symbol list to compare"]
    out = [f"{name}: {x!r} is not a defined global symbol" for x in added if x not in symbols]
    rest = sorted(set(symbols) - set(added))
    if (len(rest), sha256_lines(rest)) != (base.get("global_symbols"), base.get("global_symbols_sha256")):
        out.append(f"{name}: defined global symbols besides {added} changed ({base.get('global_symbols')} -> "
                   f"{len(rest)}, sha256 {base.get('global_symbols_sha256')} -> {sha256_lines(rest)})")
    return out


def compare(name: str, base: dict, cand: dict, base_exports: dict, cand_exports: dict,
            size_pct, cand_archives: dict | None = None, static_added: dict | None = None) -> tuple[list[str], list[str]]:
    """(problems, notes) of candidate tree facts against baseline ones. Problems: a different library
    set, symlink, SONAME, DT_NEEDED, RUNPATH, RPATH, version definitions or needs, export list, defined
    global symbols of an archive (for an archive in static_added: the baseline's plus exactly those, from
    cand_archives), or a
    normalized size above baseline * (1 + size_pct / 100); size_pct not a number is itself a problem.
    Notes: file bytes or sha256 that differ (a build is not bit-reproducible)."""
    problems, notes = [], []
    for kind in ("shared", "static"):
        if sorted(base[kind]) != sorted(cand[kind]):
            problems.append(f"{name}: {kind} libraries {sorted(base[kind])} -> {sorted(cand[kind])}")
    if base["links"] != cand["links"]:
        problems.append(f"{name}: symlinks {base['links']} -> {cand['links']}")
    numeric = number(size_pct)
    if not numeric:
        problems.append(f"{name}: size budget is {size_pct!r}, not a finite number")
    for kind in ("shared", "static"):
        for lib in sorted(set(base[kind]) & set(cand[kind])):
            b, c = base[kind][lib], cand[kind][lib]
            for key in ("soname", "needed", "runpath", "rpath", "version_defs", "version_needs") if kind == "shared" else ():
                if b.get(key) != c.get(key):
                    problems.append(f"{name}/{lib}: {key} {b.get(key)} -> {c.get(key)}")
            if kind == "shared":
                old, new = base_exports.get(lib, []), cand_exports.get(lib, [])
                if old != new:
                    problems += _diff_lines(f"{name}/{lib}: export list", old, new) or [
                        f"{name}/{lib}: export list order or duplicates differ"]
                elif b["exports_sha256"] != c["exports_sha256"]:
                    problems.append(f"{name}/{lib}: export list sha256 {b['exports_sha256']} -> {c['exports_sha256']}")
            added = (static_added or {}).get(lib) if kind == "static" else None
            if added is not None:
                problems += static_delta(f"{name}/{lib}", b, (cand_archives or {}).get(lib), added)
            elif kind == "static" and (b.get("global_symbols"), b.get("global_symbols_sha256")) != (
                    c.get("global_symbols"), c.get("global_symbols_sha256")):
                problems.append(f"{name}/{lib}: defined global symbols changed ({b.get('global_symbols')} -> "
                                f"{c.get('global_symbols')}, sha256 {b.get('global_symbols_sha256')} -> "
                                f"{c.get('global_symbols_sha256')})")
            if numeric and c["normalized_bytes"] > b["normalized_bytes"] * (1 + size_pct / 100):
                problems.append(f"{name}/{lib}: normalized size {b['normalized_bytes']} -> {c['normalized_bytes']}, "
                                f"above +{size_pct}%")
            if c["normalized_bytes"] != b["normalized_bytes"]:
                notes.append(f"{name}/{lib}: normalized size {b['normalized_bytes']} -> {c['normalized_bytes']}")
            if c["file_sha256"] != b["file_sha256"]:
                notes.append(f"{name}/{lib}: file differs ({b['file_bytes']} -> {c['file_bytes']} bytes)")
    return problems, notes


def build_time_problem(name: str, base_walls: list[float], walls: list[float], pct) -> str | None:
    """A problem if the mean clean-build wall time exceeds the baseline mean * (1 + pct / 100)."""
    if not number(pct):
        return f"{name}: build time budget is {pct!r}, not a finite number"
    if not base_walls or not walls:
        return f"{name}: no build times to compare"
    b, c = sum(base_walls) / len(base_walls), sum(walls) / len(walls)
    if c > b * (1 + pct / 100):
        return f"{name}: mean clean build {c:.1f} s, baseline {b:.1f} s, above +{pct}%"
    return None


def write_exports(root: Path, tree_name: str, exports: dict[str, list[str]]) -> None:
    d = root / BASELINE_DIR / tree_name
    d.mkdir(parents=True, exist_ok=True)
    for lib, lines in exports.items():
        (d / f"{lib}.exports").write_text("".join(f"{x}\n" for x in lines), encoding="utf-8", newline="\n")


def read_baseline(root: Path) -> tuple[dict, dict[str, dict[str, list[str]]]]:
    """(manifest, tree name -> export lists) of the committed baseline."""
    manifest = json.loads((root / BASELINE).read_text(encoding="utf-8"))
    exports: dict[str, dict[str, list[str]]] = {}
    for tree_name, tree in manifest.get("trees", {}).items():
        exports[tree_name] = {}
        for lib in tree.get("shared", {}):
            f = root / BASELINE_DIR / tree_name / f"{lib}.exports"
            exports[tree_name][lib] = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    return manifest, exports
