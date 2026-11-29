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
"""T0 host preflight: probe a host (probe), judge it against what tracer T0 needs (evaluate, report).

The probe records raw facts (platform, CPU, memory, disk, environment, library files, the exit
status and output of each tool's version command, and the predefined macros of the C compilers), so a
fixture can replay them; evaluate turns them
into rows. A row's `need` is "T0" (unmet makes the exit code 1), "later" (a later tracer or the
reference backend; reported only) or "info". Every requirement names its source at the pin; T0.md
lists the commands it serves. A tool counts only if its version command exits 0.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from .core import REPO

VERSION = re.compile(r"\d+(?:\.\d+)+[0-9A-Za-z.+~-]*")
ENV_KEYS = ("CC", "MKLROOT", "TBBROOT", "DPL_ROOT", "OPENBLASROOT", "ONEAPI_ROOT", "TLA2TOOLS")
ISA = ("sse2", "sse4_2", "avx", "avx2", "fma", "avx512f", "avx512cd", "avx512bw", "avx512dq", "avx512vl")
CI = ".github/workflows/ci.yml"
T0 = "dev/rust-migration/tracers/T0.md"
# Bazel's oldest tested compilers, by what the compiler's --version output names (dev/bazel/README.md:60).
COMPILERS = {"icx": "", "gcc": ">=11", "clang": ">=14"}

# (item, need, alternatives, source): an alternative is (executable, version arguments, constraint),
# the constraint ">=X", "==X" ({bazel} and {lean} are the pinned versions), "GNU" (output names GNU) or "".
TOOLS = [
    ("git", "T0", [("git", ["--version"], "")], "INSTALL.md:91; dev/gates/x runs git"),
    ("make", "T0", [("make", ["--version"], "")], "INSTALL.md:67; .ci/scripts/build.sh:290"),
    ("icx", "T0", [("icx", ["--version"], "")],
     f"{CI}:104 (--compiler icx); dev/make/compiler_definitions/icx.mkl.32e.mk:71"),
    ("icpx", "T0", [("icpx", ["--version"], "")], ".ci/scripts/build.sh:162-164 (CC=icx CXX=icpx)"),
    ("bazel == .bazelversion", "T0", [("bazel", ["--version"], "=={bazel}")],
     f"dev/bazel/README.md:22,41-45,58-59 (Bazelisk as bazel); .bazelversion; {T0} commands call bazel"),
    ("unzip", "T0", [("unzip", ["-v"], "")], "dev/bazel/AGENTS.md:89 (Bazel fallback archives)"),
    ("unzstd", "T0", [("unzstd", ["--version"], "")], "dev/bazel/AGENTS.md:89 (Bazel fallback archives)"),
    ("cmake >= 3.5", "T0", [("cmake", ["--version"], ">=3.5")],
     f"{T0}:7-8 (package smoke test); .ci/scripts/test.sh:282; examples/oneapi/cpp/CMakeLists.txt:17"),
    ("nm", "T0", [("nm", ["--version"], "")], f"{T0}:10-11 (full export list)"),
    ("readelf", "T0", [("readelf", ["--version"], "")], f"{T0}:12 (versions, SONAME); {CI}:435"),
    ("abidiff (libabigail)", "T0", [("abidiff", ["--version"], "")],
     f"{T0}:12 (ABI); .ci/scripts/abi_check.sh:43; {CI}:168"),
    ("GNU time", "T0", [("time", ["--version"], "GNU")], f"{T0}:13 (peak memory, time -v)"),
    ("perf", "later", [("perf", ["--version"], "")], f"{T0}:7 (x bench counters; GNU time covers peak memory)"),
    ("rustc", "later", [("rustc", ["--version"], "")], "dev/rust-migration/tracers/T1.md:8 (pins stable Rust)"),
    ("cargo", "later", [("cargo", ["--version"], "")], "dev/rust-migration/tracers/T1.md:8"),
    ("lean == lean-toolchain", "later", [("lean", ["--version"], "=={lean}")],
     "dev/formal/lean/lean-toolchain; dev/rust-migration/tracers/T4b.md:19"),
    ("lake", "later", [("lake", ["--version"], "")], "dev/rust-migration/tracers/T4b.md:19"),
    ("java (TLC)", "later", [("java", ["-version"], "")], "dev/formal/tla/run.sh:16,30"),
    ("qemu-x86_64 or Intel SDE", "later",
     [("qemu-x86_64", ["--version"], ""), ("sde64", ["--version"], ""), ("sde", ["--version"], "")],
     "dev/rust-migration/tracers/T2.md:13 (feature tiers)"),
]

# (item, need, roots in the build's order: a variable or a __deps directory; the oneAPI component it
# falls back on, or ""; file groups, each needing one of its files; source).
LIBRARIES = [
    ("MKL", "T0", ["MKLROOT"], "mkl",
     [["include/mkl_version.h"], ["lib/libmkl_core.a"], ["lib/libmkl_tbb_thread.a"], ["lib/libmkl_intel_ilp64.a"]],
     "dev/make/deps.mkl.mk:21-22,33-35 (MKLROOT); .ci/scripts/build.sh:180-186"),
    ("TBB", "T0", ["__deps/tbb/lnx", "TBBROOT"], "tbb",
     [["include/oneapi/tbb/version.h", "include/tbb/version.h"], ["lib/libtbb.so"], ["lib/libtbbmalloc.so"]],
     "makefile:249-251,264-269,288 (__deps/tbb, else TBBROOT; lib/ itself); dev/make/function_definitions/lnx32e.mk:27"),
    ("oneDPL", "T0", ["DPL_ROOT"], "dpl",
     [["include/oneapi/dpl/internal/version_impl.h", "include/oneapi/dpl/algorithm"]],
     "INSTALL.md:61; makefile:331-332 (headers only)"),
    ("OpenBLAS (ref backend)", "later", ["__deps/open_blas", "OPENBLASROOT"], "",
     [["include/openblas_config.h", "include/cblas.h"], ["lib/libopenblas.a"]],
     "dev/make/deps.ref.mk:22-24,36; dev/bazel/README.md:197"),
]
_HEADER = {
    "MKL": ("__INTEL_MKL__", "__INTEL_MKL_UPDATE__", "__INTEL_MKL_PATCH__"),
    "TBB": ("TBB_VERSION_MAJOR", "TBB_VERSION_MINOR", "TBB_VERSION_PATCH"),
    "oneDPL": ("ONEDPL_VERSION_MAJOR", "ONEDPL_VERSION_MINOR", "ONEDPL_VERSION_PATCH"),
}


@dataclass
class Row:
    need: str
    item: str
    ok: bool | None
    version: str
    found: str
    source: str
    name: str = ""  # the tool or library that met it, for the results toolchain


def parse_version(output: str) -> str:
    """The first dotted number of the first non-empty line with what is attached to it, e.g. 13.3.0 of
    `gcc (GCC) 13.3.0`, 9.3.3rc1 of `bazel 9.3.3rc1`."""
    line = next((s for s in output.splitlines() if s.strip()), "")
    m = VERSION.search(line)
    return m.group(0) if m else ""


def _key(version: str) -> tuple[int, ...]:
    m = re.match(r"\d+(?:\.\d+)*", version)
    return tuple(int(x) for x in m.group(0).split(".")) if m else ()


def meets(version: str, constraint: str, output: str = "") -> tuple[bool, str]:
    """(holds, why not) for a constraint of TOOLS."""
    if constraint == "GNU":
        return ("GNU" in output, "" if "GNU" in output else "not GNU time")
    if not constraint:
        return True, ""
    op, want = constraint[:2], constraint[2:]
    if not version:
        return False, f"version unknown, want {op}{want}"
    if op == ">=" and _key(version) < _key(want):
        return False, f"{version} < {want}"
    if op == "==" and version != want:
        return False, f"{version}, want {want}"
    return True, ""


def judge(tool: dict, constraint: str) -> tuple[bool, str, str]:
    """(ok, version, why not) of a probed tool: its version command exited 0 and meets constraint."""
    output, status = tool.get("output", ""), tool.get("status")
    if status != 0:
        first = next((s.strip() for s in output.splitlines() if s.strip()), "")
        return False, "", (f"exits {status}" if isinstance(status, int) else "cannot run") + (f": {first}" if first else "")
    version = parse_version(output)
    ok, why = meets(version, constraint, output)
    return ok, version, why


def oneapi_root(host: dict) -> str:
    """ONEAPI_ROOT, else the default oneAPI install of the host OS (INSTALL.md:123, :136)."""
    default = "C:/Program Files (x86)/Intel/oneAPI" if host.get("os") == "Windows" else "/opt/intel/oneapi"
    return host.get("env", {}).get("ONEAPI_ROOT") or default


def library_roots(host: dict, lib: tuple) -> list[tuple[str, str, bool]]:
    """(root, where it comes from, taken) of a LIBRARIES entry in the build's order: a set variable is
    taken as it is, a __deps directory when it has any entry (host `dirs`, as Make's wildcard), and the
    oneAPI layout, only while no variable is set (setvars.sh would set it), when any of its files exists."""
    _, _, origins, component, _, _ = lib
    env, roots = host.get("env", {}), []
    for origin in origins:
        if origin.startswith("__deps/"):
            root = f"{host.get('repo', '')}/{origin}"
            roots.append((root, origin, root in host.get("dirs", [])))
        elif env.get(origin):
            roots.append((env[origin].replace("\\", "/").rstrip("/"), origin, True))
    if component and not any(env.get(o) for o in origins):
        roots.append((f"{oneapi_root(host)}/{component}/latest", "oneAPI layout; source setvars.sh", False))
    return roots


def candidate_files(host: dict) -> list[str]:
    """Every file the probe looks for: library files and the TLA2TOOLS jar."""
    files = [f"{root}/{m}" for lib in LIBRARIES for root, _, _ in library_roots(host, lib) for g in lib[4] for m in g]
    return files + ([host["env"]["TLA2TOOLS"]] if host.get("env", {}).get("TLA2TOOLS") else [])


def header_version(lib: str, text: str) -> str:
    defines = dict(re.findall(r"^\s*#\s*define\s+(\w+)\s+(\d+)\s*$", text, re.M))
    parts = [defines[k] for k in _HEADER.get(lib, ()) if k in defines]
    if parts:
        return ".".join(parts)
    if lib == "MKL" and len(defines.get("INTEL_MKL_VERSION", "")) == 8:
        v = defines["INTEL_MKL_VERSION"]
        return f"{v[:4]}.{int(v[4:6])}.{int(v[6:])}"
    m = re.search(r"OPENBLAS_VERSION\s+\"\s*OpenBLAS\s+([\d.]+)", text)
    return m.group(1) if m else ""


def _tool_row(host: dict, item: str, need: str, alternatives: list, source: str) -> Row:
    pins = {"bazel": host.get("bazelversion", ""), "lean": host.get("lean_toolchain", "").rsplit(":v", 1)[-1]}
    tools, why = host.get("tools", {}), []
    for exe, _, constraint in alternatives:
        if exe not in tools:
            why.append(f"{exe} not on PATH")
            continue
        ok, version, reason = judge(tools[exe], constraint.format(**pins))
        if ok:
            return Row(need, item, True, version or "?", tools[exe].get("path", exe), source, exe)
        why.append(f"{exe} {reason}")
    return Row(need, item, False, "-", "; ".join(why), source)


def _bazel_compiler_row(host: dict, linux_x86: bool) -> Row:
    """The C++ compiler Bazel takes on Linux: CC when set, placed by the first of gcc, clang, cl, icx, icpx
    in it (cl: generic flags), else the first of icx, gcc and clang on PATH, else (x86-64) the gcc it
    downloads. It must run, and its predefined macros (not its name or version text, which wrappers
    such as ccache change) tell whether it is icx, clang or gcc, which version, and so the oldest tested
    version it must meet."""
    item, source = "Bazel C++ compiler", "dev/bazel/README.md:60,140-150; dev/bazel/toolchains/common.bzl:62-82"
    tools, env = host.get("tools", {}), host.get("env", {})
    if "CC" in env:
        cc = env["CC"]
        family = next((f for f in ("gcc", "clang", "cl", "icx", "icpx") if f in cc), None)
        if family is None:
            return Row("T0", item, False, "-", f"CC={cc} is not a supported compiler (gcc, clang or icx)", source)
        label, tool = f"CC={cc}" + (" (Bazel places it as cl: generic flags)" if family == "cl" else ""), tools.get("$CC")
        if tool is None:
            return Row("T0", item, False, "-", f"{label} not found", source)
    else:
        family = next((f for f in ("icx", "gcc", "clang") if f in tools), None)
        if family is None:
            return Row("T0", item, linux_x86, "-", "none on PATH; " + (
                "Bazel downloads its pinned gcc" if linux_x86 else "only a Linux x86-64 host downloads gcc"), source)
        label, tool = family, tools[family]
    runs, _, why = judge(tool, "")
    if not runs:
        return Row("T0", item, False, "-", f"{label} {why}", source)
    listed, _, why = judge({"status": tool.get("macros_status"), "output": tool.get("macros", "")}, "")
    if not listed:
        return Row("T0", item, False, "-", f"{label}: cannot list its predefined macros ({why})", source)
    compiler = compiler_of(tool.get("macros", ""))
    if compiler is None:
        return Row("T0", item, False, "-", f"{label}: its predefined macros name no icx, clang or gcc", source)
    actual, version = compiler
    ok, why = meets(version, COMPILERS[actual])
    found = f"{label}, {actual} ({tool.get('path', '')})" if ok else f"{label}, {actual} {why}"
    # Its own results key: CC may be another icx (or icpx) than the one on PATH.
    return Row("T0", item, ok, f"{actual} {version}" if ok else "-", found, source, "bazel_cc" if ok else "")


# The preprocessor run that lists a C compiler's predefined macros, on empty input.
MACROS = ["-dM", "-E", "-x", "c", "-"]


def compiler_of(macros: str) -> tuple[str, str] | None:
    """(icx, clang or gcc; its version) from a C compiler's predefined macros: icx defines
    __INTEL_LLVM_COMPILER (YYYYMMPP) besides __clang__, clang __clang__, gcc only __GNUC__. None if
    none is defined."""
    d = dict(re.findall(r"^\s*#define\s+(\w+)\s+(\S+)\s*$", macros, re.M))
    v = d.get("__INTEL_LLVM_COMPILER", "")
    if v.isdigit() and len(v) == 8:
        return "icx", f"{v[:4]}.{int(v[4:6])}.{int(v[6:])}"
    family = "clang" if "__clang__" in d else "gcc"
    keys = ("__clang_major__", "__clang_minor__", "__clang_patchlevel__") if family == "clang" else (
        "__GNUC__", "__GNUC_MINOR__", "__GNUC_PATCHLEVEL__")
    parts = [d.get(k, "") for k in keys]
    return (family, ".".join(parts)) if all(p.isdigit() for p in parts) else None


def _library_row(host: dict, lib: tuple) -> Row:
    item, need, _, _, groups, source = lib
    files, roots = host.get("files", {}), library_roots(host, lib)

    def present(root: str) -> list[bool]:
        return [any(f"{root}/{m}" in files for m in g) for g in groups]
    chosen = next(((root, origin) for root, origin, taken in roots
                   if taken or (origin.startswith("oneAPI") and any(present(root)))), None)
    if chosen is None:
        return Row(need, item, False, "-", f"not found ({', '.join(o for _, o, _ in roots) or 'no root'})", source)
    root, origin = chosen
    lacking = [g[0] for g, ok in zip(groups, present(root)) if not ok]
    if lacking:
        return Row(need, item, False, "-", f"{root} ({origin}) lacks {', '.join(lacking)}", source)
    header = next(f"{root}/{m}" for m in groups[0] if f"{root}/{m}" in files)
    return Row(need, item, True, header_version(item, files[header]) or "?", f"{root} ({origin})", source,
               item.split()[0])


def evaluate(host: dict) -> list[Row]:
    """The rows of a probed (or recorded) host."""
    os_name, arch = host.get("os", "?"), str(host.get("arch", "?"))
    flags = set(host.get("cpu_flags", []))
    x86 = arch.lower() in ("x86_64", "amd64")
    py = host.get("python", "")
    ram, disk = host.get("ram_bytes"), host.get("disk_free_bytes")
    rows = [
        Row("T0", "Linux x86-64 host", os_name == "Linux" and x86, "-", f"{os_name} {arch}", f"{T0}:17,43"),
        Row("info", "cpu", None, "-", f"{host.get('cpu_model') or '?'}; {' '.join(sorted(flags)) or 'no ISA flags'}", ""),
        Row("T0", "avx2", "avx2" in flags, "-", "in cpu flags" if "avx2" in flags else "not in cpu flags",
            f"{CI}:326,429,540 (bazel test --cpu=avx2)"),
        Row("later", "avx512f", "avx512f" in flags, "-", "in cpu flags" if "avx512f" in flags else "not in cpu flags",
            "dev/rust-migration/tracers/T2.md:13 (tiers SSE2, AVX2, AVX-512)"),
        Row("info", "cores (logical)", None, str(host.get("cores", "?")), "", ""),
        Row("info", "RAM", None, f"{ram / 2**30:.1f} GiB" if ram else "?", "", ""),
        Row("info", "free disk", None, f"{disk / 2**30:.1f} GiB" if disk else "?", host.get("repo", ""), ""),
    ]
    ok, why = meets(py, ">=3.11")
    rows.append(Row("T0", "python >= 3.11", ok, py or "?", host.get("python_path", "") if ok else why, "AGENTS.md:101",
                    "python"))
    rows += [_tool_row(host, *t) for t in TOOLS]
    rows.append(_bazel_compiler_row(host, os_name == "Linux" and x86))
    rows += [_library_row(host, lib) for lib in LIBRARIES]
    jar = host.get("env", {}).get("TLA2TOOLS", "")
    rows.append(Row("later", "TLA2TOOLS (tla2tools.jar)", bool(jar) and jar in host.get("files", {}), "-",
                    jar or "TLA2TOOLS not set", "dev/formal/tla/run.sh:16-18"))
    return rows


def exit_code(rows: list[Row]) -> int:
    return 1 if any(r.need == "T0" and not r.ok for r in rows) else 0


def report(host: dict, out) -> tuple[int, list[Row]]:
    """Print the table and one `missing: <item> (<why>)` line per T0 requirement not met; (exit code, rows)."""
    rows = evaluate(host)
    print(f"T0 preflight ({T0}): nothing is built or run; T0 needs the rows marked T0", file=out)
    print(f"{'need':6} {'item':36} {'status':8} {'version':12} {'found':40} source", file=out)
    for r in rows:
        status = "info" if r.ok is None else "ok" if r.ok else "MISSING" if r.need == "T0" else "absent"
        print(f"{r.need:6} {r.item:36} {status:8} {r.version:12} {r.found:40} {r.source}", file=out)
    missing = [r for r in rows if r.need == "T0" and not r.ok]
    for r in missing:
        print(f"missing: {r.item} ({r.found})", file=out)
    code = exit_code(rows)
    print(f"T0 preflight: {len(missing)} T0 requirement(s) missing; exit {code}", file=out)
    return code, rows


def _run(path: str, args: list[str], timeout: int = 300) -> tuple[int | None, str]:
    """(exit status, stdout and stderr) of a version command, status None if it did not run; bazelisk
    installed as bazel may first fetch the pinned Bazel."""
    try:
        proc = subprocess.run([path, *args], cwd=REPO, capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"error: {e}"
    return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", "replace")


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")[:65536] if Path(path).is_file() else ""
    except OSError:
        return ""


def _cpu(which) -> tuple[str, list[str]]:
    """(model, ISA flags of ISA) of this host's CPU."""
    model, flags = "", set()
    if Path("/proc/cpuinfo").is_file():
        info = _read("/proc/cpuinfo")
        m = re.search(r"^model name\s*:\s*(.+)$", info, re.M)
        model = m.group(1).strip() if m else model
        f = re.search(r"^flags\s*:\s*(.+)$", info, re.M)
        flags = set(f.group(1).split()) if f else set()
    elif sys.platform == "win32":
        import ctypes
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                model = str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
        present = ctypes.windll.kernel32.IsProcessorFeaturePresent
        flags = {name for pf, name in ((10, "sse2"), (38, "sse4_2"), (39, "avx"), (40, "avx2"), (41, "avx512f"))
                 if present(pf)}
    elif sys.platform == "darwin" and (sysctl := which("sysctl")):
        model = _run(sysctl, ["-n", "machdep.cpu.brand_string"], 10)[1].strip() or model
        text = _run(sysctl, ["-n", "machdep.cpu.features", "machdep.cpu.leaf7_features"], 10)[1]
        flags = {w.lower().replace(".", "_") for w in text.split()}
    return model, sorted(flags & set(ISA))


def _ram(which) -> int | None:
    if Path("/proc/meminfo").is_file():
        m = re.search(r"^MemTotal:\s*(\d+)\s*kB", _read("/proc/meminfo"), re.M)
        return int(m.group(1)) * 1024 if m else None
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("total", "avail", "page", "apage", "virt", "avirt", "aext")]
        s = Status(dwLength=ctypes.sizeof(Status))
        return int(s.total) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else None
    if sys.platform == "darwin" and (sysctl := which("sysctl")):
        out = _run(sysctl, ["-n", "hw.memsize"], 10)[1].strip()
        return int(out) if out.isdigit() else None
    return None


def _tool(path: str, args: list[str], compiler: bool = False) -> dict:
    status, output = _run(path, args)
    tool = {"path": path, "status": status, "output": output}
    if compiler:
        tool["macros_status"], tool["macros"] = _run(path, MACROS)
    return tool


def environment(environ) -> dict:
    """The ENV_KEYS a host sets: an empty one counts as unset, except CC, which Bazel takes as set."""
    return {k: environ[k] for k in ENV_KEYS if environ.get(k) or (k == "CC" and k in environ)}


def entry_dirs(host: dict) -> list[str]:
    """The __deps roots with an entry Make's wildcard `*` matches (one not starting with a dot)."""
    deps = [root for lib in LIBRARIES for root, origin, _ in library_roots(host, lib) if origin.startswith("__deps/")]
    return [d for d in deps if Path(d).is_dir() and any(not p.name.startswith(".") for p in Path(d).iterdir())]


def probe(environ=None, repo: Path = REPO, which=shutil.which) -> dict:
    """Raw facts of this host, in the form a fixture's host.toml records; a fixture passes its own
    environment, tree and PATH lookup."""
    model, flags = _cpu(which)
    host = {
        "os": platform.system(), "arch": platform.machine(), "cpu_model": model, "cpu_flags": flags,
        "cores": os.cpu_count(), "ram_bytes": _ram(which), "disk_free_bytes": shutil.disk_usage(repo).free,
        "python": platform.python_version(), "python_path": sys.executable, "repo": repo.as_posix(),
        "bazelversion": _read(str(repo / ".bazelversion")).strip(),
        "lean_toolchain": _read(str(repo / "dev/formal/lean/lean-toolchain")).strip(),
        "env": environment(os.environ if environ is None else environ),
    }
    host["dirs"] = entry_dirs(host)
    # Only version headers are read; other files (libraries, a jar, a header without suffix) just exist.
    host["files"] = {f: _read(f) if f.endswith(".h") else "" for f in candidate_files(host) if Path(f).is_file()}
    exes = {exe: args for _, _, alternatives, _ in TOOLS for exe, args, _ in alternatives}
    exes.update({c: ["--version"] for c in ("gcc", "clang")})
    host["tools"] = {exe: _tool(path, args, exe in COMPILERS) for exe, args in exes.items() if (path := which(exe))}
    cc = host["env"].get("CC")
    if cc and (path := which(cc)):
        host["tools"]["$CC"] = _tool(path, ["--version"], True)
    return host


def results_entry(host: dict, rows: list[Row], code: int) -> dict:
    """The data and toolchain of the preflight's entry in the T0 results JSON."""
    toolchain = {r.name: r.version for r in rows if r.ok and r.name and r.version not in ("-", "?", "")}
    facts = {k: host.get(k) for k in ("os", "arch", "cpu_model", "cpu_flags", "cores", "ram_bytes", "disk_free_bytes")}
    return {"exit_code": code, "toolchain": toolchain,
            "data": {"host": facts, "rows": [asdict(r) for r in rows],
                     "missing": [r.item for r in rows if r.need == "T0" and not r.ok]}}
