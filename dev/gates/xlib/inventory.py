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
"""Reuse inventory: what oneDAL takes from MKL/OpenBLAS, TBB and its own helpers, read at one commit."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from .core import run

OUTPUT = "dev/gates/reuse-inventory.md"
EXT = "cpp/daal/src/externals"
NOT_EXT = f":(exclude){EXT}"
DAAL_INCLUDE = r'#\s*include\s*[<"](daal/|src/|include/|algorithms/|services/|data_management/)'


class Tree:
    """Read-only view of one commit."""

    def __init__(self, repo: Path, sha: str):
        self.repo, self.sha = repo, sha

    def show(self, path: str) -> str:
        proc = run(["git", "show", f"{self.sha}:{path}"], cwd=self.repo, check=False)
        return proc.stdout.decode("utf-8", "replace").replace("\r\n", "\n") if proc.returncode == 0 else ""

    def grep(self, pattern: str, *paths: str) -> list[tuple[str, str]]:
        """(path, match) for every match of an extended regex."""
        cmd = ["git", "grep", "-o", "-I", "-E", "-e", pattern, self.sha, "--", *(paths or ["."])]
        proc = run(cmd, cwd=self.repo, check=False)
        if proc.returncode > 1:
            raise RuntimeError(proc.stderr.decode("utf-8", "replace"))
        out = []
        for line in proc.stdout.decode("utf-8", "replace").splitlines():
            _, path, match = line.split(":", 2)
            out.append((path, match))
        return out

    def ls(self, prefix: str, dirs: bool = False) -> list[str]:
        args = ["git", "ls-tree", "-r", "--name-only"] + (["-d"] if dirs else []) + [self.sha, "--", prefix]
        return run(args, cwd=self.repo).stdout.decode("utf-8", "replace").split()


class WorkTree(Tree):
    """Read-only view of the work tree: tracked and untracked files, not ignored ones."""

    def __init__(self, repo: Path):
        super().__init__(repo, "")

    def grep(self, pattern: str, *paths: str) -> list[tuple[str, str]]:
        cmd = ["git", "grep", "--untracked", "-o", "-I", "-E", "-e", pattern, "--", *(paths or ["."])]
        proc = run(cmd, cwd=self.repo, check=False)
        if proc.returncode > 1:
            raise RuntimeError(proc.stderr.decode("utf-8", "replace"))
        return [tuple(line.split(":", 1)) for line in proc.stdout.decode("utf-8", "replace").splitlines()]

    def ls(self, prefix: str, dirs: bool = False) -> list[str]:
        out = run(["git", "ls-files", "-co", "--exclude-standard", "--", prefix], cwd=self.repo).stdout
        return [f for f in out.decode("utf-8", "replace").splitlines() if (self.repo / f).is_file()]


def daal_include_files(t: "Tree") -> list[str]:
    """Files under cpp/oneapi/dal that include a DAAL header: by DAAL include root, or by a bare
    name that only cpp/daal has (such as daal_version.h in onedal_dll.rc)."""
    found = {p for p, _ in t.grep(DAAL_INCLUDE, "cpp/oneapi/dal")}
    only_daal = {f.rsplit("/", 1)[-1] for f in t.ls("cpp/daal")} - {f.rsplit("/", 1)[-1] for f in t.ls("cpp/oneapi")}
    for path, m in t.grep(r'#\s*include\s*[<"][^/<>"]+[>"]', "cpp/oneapi/dal"):
        if re.sub(r'.*[<"]([^<>"]+)[>"].*', r"\1", m) in only_daal:
            found.add(path)
    return sorted(found)


def _symbols(text: str, pattern: str) -> set[str]:
    return {s for s in re.findall(pattern, text, re.S) if s != "f_name"}


def _macro_symbols(text: str, macro: str, sym: str) -> set[str]:
    """Symbols matching `sym` in the first argument of every `macro(` call, nested parentheses included."""
    found = set()
    for m in re.finditer(macro + r"\(\s*", text):
        i = j = m.end()
        depth = 0
        while j < len(text) and not (depth == 0 and text[j] in ",)"):
            depth += {"(": 1, ")": -1}.get(text[j], 0)
            j += 1
        found |= set(re.findall(sym, text[i:j]))
    return found - {"f_name", "std", "double", "size_t", "sizeof", "static_cast"}


_METHOD = re.compile(r"static\s+[\w\s\*:<>]*?\b(\w+)\s*\(")


def _bodies(text: str) -> dict[str, str]:
    """Method name -> the text of its bodies (all overloads) in a backend header."""
    out: dict[str, str] = defaultdict(str)
    for m in _METHOD.finditer(text):
        i, depth = m.end(), 1
        while i < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
        while i < len(text) and text[i] not in "{;":
            i += 1
        if i >= len(text) or text[i] == ";":
            continue
        j, depth = i, 0
        while j < len(text):
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            if depth == 0:
                break
            j += 1
        out[m.group(1)] += text[i : j + 1]
    return out


def _blas_name(sym: str) -> str:
    """xsyrk, xxsyrk, dsyrk, ssyrk_, mkl_domatcopy_ -> syrk / omatcopy."""
    if sym.startswith("x"):
        return re.sub(r"^xx?", "", sym)
    return re.sub(r"^(mkl_)?[sd]", "", sym).rstrip("_")


def _vml_name(sym: str) -> str:
    """vExp, vmdExp, vsAdd -> Exp / Add."""
    return re.sub(r"^v(m?[sd])?(?=[A-Z])", "", sym)


def _users(tree: Tree, names: list[str], prefix: str = r"\b") -> dict[str, set[str]]:
    users: dict[str, set[str]] = defaultdict(set)
    if not names:
        return users
    for path, match in tree.grep(prefix + "(" + "|".join(sorted(names)) + r")\s*[(<]", "cpp", NOT_EXT):
        users[re.sub(r"[\s(<]+$", "", match)].add(path)
    return users


def _family(tree: Tree, wrapper: str, method_rx: str, name, mkl: tuple[str, str, str], ref: tuple[str, str] | None) -> list[str]:
    """One row per routine: wrapper methods, the MKL and reference symbols their backend bodies call,
    and the files calling a wrapper. A symbol outside any method body gets a row of its own name."""
    methods = sorted(set(re.findall(method_rx, tree.show(f"{EXT}/{wrapper}"))))
    by_routine: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for m in methods:
        by_routine[name(m)]["wrap"].add(m)
    sources = [("mkl", mkl[0], lambda t: _macro_symbols(t, mkl[1], mkl[2]))]
    if ref:
        sources.append(("ref", ref[0], lambda t: _symbols(t, ref[1])))
    for kind, file, find in sources:
        text = tree.show(f"{EXT}/{file}")
        placed = set()
        for method, body in _bodies(text).items():
            syms = find(body)
            if syms:
                by_routine[name(method)][kind] |= syms
                placed |= syms
        for s in find(text) - placed:
            by_routine[name(s)][kind].add(s)
    users = _users(tree, methods)
    rows = ["| Routine | Wrapper methods | MKL | Reference | Files calling |", "|---|---|---|---|---|"]
    for r in sorted(by_routine):
        d = by_routine[r]
        files = set().union(set(), *(users.get(m, set()) for m in d["wrap"]))
        cells = [", ".join(sorted(d[k])) or "-" for k in ("wrap", "mkl", "ref")]
        rows.append(f"| {r} | {' | '.join(cells)} | {len(files)} |")
    if len(rows) == 2:
        rows.append("| none found | - | - | - | 0 |")
    return rows


def _count_table(title: str, users: dict[str, set[str]], names: list[str]) -> list[str]:
    rows = [f"| {title} | Files referencing |", "|---|---|"]
    rows += [f"| {n} | {len(users.get(n, set()))} |" for n in sorted(names)]
    return rows if names else rows + ["| none found | 0 |"]


THREAD_KINDS = [
    ("parallel for", r"threader_for"),
    ("reduce", r"reduce"),
    ("sort", r"sort"),
    ("thread-local storage", r"_t?ls(_|$)"),
    ("mutex", r"mutex"),
    ("task group", r"task_group"),
    ("other", r"."),
]
THREAD_WRAPPERS = ["threader_for", "threader_for_blocked", "static_threader_for", "threader_reduce",
                   "static_threader_reduce", "tls", "static_tls", "ls", "parallel_sort"]


def _thread_kind(name: str) -> str:
    for kind, rx in THREAD_KINDS:
        if re.search(rx, name):
            return kind
    return "other"


HELPERS = [
    ("qSort", "cpp/daal/src/algorithms/service_sort.h", ["qSort"]),
    ("max-heap", "cpp/daal/src/algorithms/service_heap.h", ["makeMaxHeap", "popMaxHeap", "pushMaxHeap", "sortMaxHeap"]),
    ("HashTable", "cpp/daal/src/algorithms/service_hash_table.h", ["HashTable"]),
    ("pairwise distances", "cpp/daal/src/algorithms/service_kernel_math.h",
     ["PairwiseDistances", "EuclideanDistances", "MinkowskiDistances", "ChebyshevDistances", "createPairwiseDistances"]),
    ("finiteness check", "cpp/daal/src/data_management/finiteness_checker.h", ["allValuesAreFinite", "allValuesAreFiniteImpl"]),
    ("memory", "cpp/daal/src/externals/service_memory.h",
     ["service_malloc", "service_calloc", "service_free", "service_scalable_malloc", "service_scalable_calloc", "service_scalable_free"]),
    ("arrays", "cpp/daal/src/services/service_arrays.h", ["TArray", "TArrayCalloc", "TArrayScalable", "TArrayScalableCalloc"]),
]


def generate(repo: Path, sha: str) -> str:
    t = Tree(repo, sha)
    out = [
        f"# Reuse inventory at {sha}",
        "",
        "Generated by `python dev/gates/tools/reuse_inventory.py --write` from the commit in",
        "`dev/gates/pin.toml`; `x check` fails when this file differs from a fresh run.",
        "Rules: [ADR 0002](../../docs/adr/0002-reuse-versus-invent.md). \"Files calling\" counts files",
        f"under `cpp/` outside `{EXT}/` that call a wrapper method of the routine.",
        "",
        "## Dense BLAS (`service_blas.h`)",
        "",
    ]
    method = r"static\s+[\w\s\*:<>]*?\b(x{1,2}[a-z]\w*)\s*\("
    ref_sym = r"\b([sd][a-z0-9]+_)\s*\("
    fortran = r"\b((?:mkl_)?[sd][a-z0-9]+_?)\b"
    out += _family(t, "service_blas.h", method, _blas_name,
                   ("service_blas_mkl.h", r"__DAAL_MKLFN_CALL_(?:RETURN_)?BLAS", fortran), ("service_blas_ref.h", ref_sym))
    out += ["", "## LAPACK (`service_lapack.h`)", ""]
    out += _family(t, "service_lapack.h", method, _blas_name,
                   ("service_lapack_mkl.h", r"__DAAL_MKLFN_CALL_(?:RETURN_)?LAPACK", fortran), ("service_lapack_ref.h", ref_sym))
    sp_methods = sorted(set(re.findall(method, t.show(f"{EXT}/service_spblas.h"))))
    sp_mkl = sorted(_symbols(t.show(f"{EXT}/service_spblas_mkl.h"), r"\b(mkl_sparse_\w+)\s*\("))
    sp_ref = sorted(set(re.findall(method, t.show(f"{EXT}/service_spblas_ref.h"))))
    sp_users = _users(t, ["SpBlas", "SpBlasInst"])
    out += ["", "## Sparse BLAS (`service_spblas.h`)", "",
            f"Wrapper methods: {', '.join(sp_methods) or 'none'}.",
            f"MKL calls (`service_spblas_mkl.h`): {', '.join(sp_mkl) or 'none'}.",
            f"Reference (`service_spblas_ref.h`, in-house CSR loops): {', '.join(sp_ref) or 'none'}.",
            f"Files referencing `SpBlas` or `SpBlasInst`: {len(set().union(set(), *sp_users.values()))}."]
    out += ["", "## Vector math (`service_math.h`)", "",
            "Reference: in-house loops over `<cmath>` in `service_math_ref.h`.", ""]
    out += _family(t, "service_math.h", r"static\s+[\w\s\*:<>]*?\b(v[A-Z]\w*)\s*\(", _vml_name,
                   ("service_math_mkl.h", r"__DAAL_MKLFN_CALL_MATH", r"\b(v[ms]?[sd][A-Z]\w*)\b"), None)
    vsl, vsl_sym = r"__DAAL_VSLFN_CALL\w*", r"\b(vsl\w+|[vsdi]{1,2}Rng\w+)\b"
    rng_mkl = sorted(_macro_symbols(t.show(f"{EXT}/service_rng_mkl.h"), vsl, vsl_sym))
    rng_open = sorted(_symbols(t.show(f"{EXT}/service_rng_openrng.h"), r"\b(vsl[A-Z]\w+|v[sdi]Rng\w+)\b"))
    rng_users = _users(t, ["RNGs", "RNGsInst", "BaseRNGs", "BaseRNGsInst"])
    out += ["", "## Random numbers (`service_rng.h`)", "", "| Backend | Calls |", "|---|---|",
            f"| MKL VSL (`service_rng_mkl.h`) | {', '.join(rng_mkl) or '-'} |",
            f"| OpenRNG (`service_rng_openrng.h`) | {', '.join(rng_open) or '-'} |", ""]
    out += _count_table("RNG wrapper", rng_users, ["RNGs", "RNGsInst", "BaseRNGs", "BaseRNGsInst"])
    stat_text = t.show(f"{EXT}/service_stat_mkl.h")
    ss_calls = sorted(_macro_symbols(stat_text, vsl, vsl_sym))
    ss_tasks = sorted(set(re.findall(r"\b(VSL_SS_(?!ERROR|ED_|MATRIX)\w+)", stat_text)))
    stat_methods = sorted(set(re.findall(r"static\s+[\w\s\*:<>]*?\b(x\w+)\s*\(", t.show(f"{EXT}/service_stat.h"))))
    out += ["", "## Summary statistics (`service_stat.h`)", "", "| Item | Values |", "|---|---|",
            f"| MKL VSL SS calls | {', '.join(ss_calls) or '-'} |",
            f"| MKL VSL SS estimates and methods | {', '.join(ss_tasks) or '-'} |",
            "| Reference | in-house loops in `service_stat_ref.h` |", ""]
    out += _count_table("Wrapper method", _users(t, stat_methods), stat_methods)

    serv: dict[str, set[str]] = defaultdict(set)
    for path, m in t.grep(r"\b(MKL_[A-Za-z]\w*|mkl_serv_\w+|mkl_set_\w+)\s*\(", EXT):
        name = re.sub(r"[\s(]+$", "", m)
        if name not in ("MKL_INT", "MKL_UINT", "MKL_INT64"):
            serv[name].add(path.rsplit("/", 1)[-1])
    out += ["", "## MKL service calls", "", "| Call | Files in `" + EXT + "` |", "|---|---|"]
    out += [f"| {n} | {', '.join(sorted(serv[n]))} |" for n in sorted(serv)] or ["| none found | - |"]

    daal_thr =sorted(set(re.findall(r"\b(_daal_\w+)\s*\(", t.show("cpp/daal/src/threading/threading.h"))))
    onedal_thr = sorted(set(re.findall(r"\b(_onedal_\w+)\s*\(", t.show("cpp/oneapi/dal/detail/threading.hpp"))))
    tbb_files = sorted({p for p, _ in t.grep(r'#\s*include\s*[<"](oneapi/)?tbb/', "cpp")})
    out += ["", "## Threading (TBB behind C entry points)", "",
            "DAAL entry points are declared in `cpp/daal/src/threading/threading.h`, oneDAL ones in",
            "`cpp/oneapi/dal/detail/threading.hpp`.",
            f"Files including TBB headers directly: {', '.join(f'`{f}`' for f in tbb_files) or 'none'}.", "",
            "| Kind | DAAL C entry points | oneDAL C entry points |", "|---|---|---|"]
    for kind, _ in THREAD_KINDS:
        cells = [", ".join(n for n in names if _thread_kind(n) == kind) or "-" for names in (daal_thr, onedal_thr)]
        out.append(f"| {kind} | {' | '.join(cells)} |")
    wrap_users = _users(t, THREAD_WRAPPERS)
    out += ["", "| C++ wrapper | Files under `cpp/daal` | Files under `cpp/oneapi` |", "|---|---|---|"]
    for n in THREAD_WRAPPERS:
        files = wrap_users.get(n, set())
        daal_n = sum(f.startswith("cpp/daal/") for f in files)
        out.append(f"| {n} | {daal_n} | {sum(f.startswith('cpp/oneapi/') for f in files)} |")

    cpu_files = [f for f in t.ls("cpp/oneapi/dal/detail") if re.match(r"cpp/oneapi/dal/detail/cpu", f)]
    cpu_files += [f for f in t.ls("cpp/oneapi/dal/backend/dispatcher_cpu.hpp")]
    daal_cpu = [f for f in ("cpp/daal/src/services/env_detect.cpp", "cpp/daal/src/services/cpu_type.h",
                            "cpp/daal/src/externals/service_dispatch.h") if t.show(f)]
    dispatch_users = _users(t, ["dispatch_by_cpu"])
    out += ["", "## CPU detection and dispatch", "", "| Side | Files |", "|---|---|",
            f"| oneDAL | {', '.join(f'`{f}`' for f in cpu_files) or '-'} |",
            f"| DAAL | {', '.join(f'`{f}`' for f in daal_cpu) or '-'} |", "",
            f"Files calling `dispatch_by_cpu`: {len(dispatch_users.get('dispatch_by_cpu', set()))}.", ""]

    rows = ["| Helper | Defined in | Names | Takes NumericTable | Files referencing |", "|---|---|---|---|---|"]
    for label, header, names in HELPERS:
        text = t.show(header)
        if not text:
            continue
        users = _users(t, names)
        files = set().union(*(users.get(n, set()) for n in names)) - {header}
        rows.append(f"| {label} | `{header}` | {', '.join(names)} | {'yes' if 'NumericTable' in text else 'no'} | {len(files)} |")
    out += ["## Helpers", ""] + (rows if len(rows) > 2 else rows + ["| none found | - | - | - | 0 |"])

    ipp = t.grep(r'\bipp[a-z][A-Za-z0-9_]*\s*\(|#\s*include\s*[<"]ipp|\bIpp(8u|16s|16u|32s|32u|32f|64f|Status)\b', ".")
    ipp_vars = sorted({p for p, _ in t.grep(r"daaldep\.[a-z0-9.]*ipp\b", ".")})
    out += ["", "## IPP", "",
            f"IPP calls, includes or types: {len(ipp)}" + (f" ({', '.join(sorted({p for p, _ in ipp}))})" if ipp else "") + ".",
            f"Files naming the `daaldep.*ipp` make variable: {', '.join(f'`{f}`' for f in ipp_vars) or 'none'}."]

    inc = daal_include_files(t)
    interop = sorted({p for p, _ in t.grep(r"call_daal_kernel", "cpp/oneapi/dal/algo")})
    cpu_algos = [d for d in t.ls("cpp/oneapi/dal/algo", dirs=True) if re.fullmatch(r"cpp/oneapi/dal/algo/[^/]+/backend/cpu", d)]
    out += ["", "## DAAL coupling", "", "| Metric | Value |", "|---|---|",
            f"| Files under `cpp/oneapi/dal` including DAAL headers | {len(inc)} |",
            f"| Files under `cpp/oneapi/dal/algo` calling `call_daal_kernel*` | {len(interop)} |",
            f"| Algorithms with `backend/cpu` | {len(cpu_algos)} |",
            f"| Files under `cpp/daal` | {len(t.ls('cpp/daal'))} |", ""]
    return "\n".join(out)
