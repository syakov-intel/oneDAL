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

The probe records raw facts (platform, CPU, memory, disk, environment, version headers, `--version`
output of each tool), so a fixture can replay them; evaluate turns them into rows. A row's `need` is
"T0" (missing makes the exit code 1), "later" (a later tracer or the reference backend; reported only)
or "info". Every requirement names its source at the pin; T0.md lists the commands it serves.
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

VERSION = re.compile(r"\d+(?:\.\d+)+")
ENV_KEYS = ("MKLROOT", "TBBROOT", "DPL_ROOT", "OPENBLASROOT", "ONEAPI_ROOT", "TLA2TOOLS")
ISA = ("sse2", "sse4_2", "avx", "avx2", "fma", "avx512f", "avx512cd", "avx512bw", "avx512dq", "avx512vl")
CI = ".github/workflows/ci.yml"
T0 = "dev/rust-migration/tracers/T0.md"

# (item, need, alternatives, source): an alternative is (executable, version arguments, constraint),
# the constraint ">=X", "==X" ({bazel} and {lean} are the pinned versions), "GNU" (output names GNU) or "".
TOOLS = [
    ("git", "T0", [("git", ["--version"], "")], "INSTALL.md:91; dev/gates/x runs git"),
    ("make", "T0", [("make", ["--version"], "")], "INSTALL.md:67; .ci/scripts/build.sh:290"),
    ("icx", "T0", [("icx", ["--version"], "")],
     f"{CI}:104 (--compiler icx); dev/make/compiler_definitions/icx.mkl.32e.mk:71"),
    ("icpx", "T0", [("icpx", ["--version"], "")], ".ci/scripts/build.sh:166-168 (CC=icx CXX=icpx)"),
    ("gcc >= 11 or clang >= 14", "T0", [("gcc", ["--version"], ">=11"), ("clang", ["--version"], ">=14")],
     f"dev/bazel/README.md:60 (Bazel host compiler); {CI}:368-370 (covariance on gcc 11)"),
    ("bazel == .bazelversion, or bazelisk", "T0",
     [("bazelisk", [], ""), ("bazel", ["--version"], "=={bazel}")], "dev/bazel/README.md:58-59; .bazelversion"),
    ("unzip", "T0", [("unzip", ["-v"], "")], "dev/bazel/AGENTS.md:89 (Bazel fallback archives)"),
    ("unzstd", "T0", [("unzstd", ["--version"], "")], "dev/bazel/AGENTS.md:89 (Bazel fallback archives)"),
    ("cmake >= 3.5", "T0", [("cmake", ["--version"], ">=3.5")],
     f"{T0}:7-8 (package smoke test); .ci/scripts/test.sh:282; examples/oneapi/cpp/CMakeLists.txt:17"),
    ("nm", "T0", [("nm", ["--version"], "")], f"{T0}:10-11 (full export list)"),
    ("readelf", "T0", [("readelf", ["--version"], "")], f"{T0}:12 (versions, SONAME); {CI}:441"),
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

# (item, need, the variable a root comes from or "", default oneAPI component, marker files, source).
LIBRARIES = [
    ("MKL", "T0", ["MKLROOT"], "mkl", ["include/mkl_version.h"],
     "dev/make/deps.mkl.mk:21 (MKLROOT); .ci/scripts/build.sh:177-185"),
    ("TBB", "T0", ["__deps/tbb/lnx", "TBBROOT"], "tbb", ["include/oneapi/tbb/version.h", "include/tbb/version.h"],
     "makefile:249-251 (__deps/tbb or TBBROOT); INSTALL.md:60"),
    ("oneDPL", "T0", ["DPL_ROOT"], "dpl",
     ["include/oneapi/dpl/internal/version_impl.h", "include/oneapi/dpl/algorithm"], "INSTALL.md:61; makefile:331"),
    ("OpenBLAS (ref backend)", "later", ["__deps/open_blas", "OPENBLASROOT"], "",
     ["include/openblas_config.h", "include/cblas.h"], "dev/make/deps.ref.mk:22-24; dev/bazel/README.md:197"),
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
    """The first dotted number of the first non-empty line, e.g. 13.2.0 of `gcc --version`."""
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
    if op == "==" and _key(version) != _key(want):
        return False, f"{version}, want {want}"
    return True, ""


def oneapi_root(host: dict) -> str:
    """ONEAPI_ROOT, else the default oneAPI install of the host OS (INSTALL.md:123, :136)."""
    default = "C:/Program Files (x86)/Intel/oneAPI" if host.get("os") == "Windows" else "/opt/intel/oneapi"
    return host.get("env", {}).get("ONEAPI_ROOT") or default


def library_roots(host: dict, lib: tuple) -> list[tuple[str, str]]:
    """(root, where it comes from) candidates of a LIBRARIES entry, in the order the build uses them; the
    oneAPI layout only while its variable is unset, since the build takes a set variable as it is."""
    _, _, origins, component, _, _ = lib
    env, roots = host.get("env", {}), []
    for origin in origins:
        if origin.startswith("__deps/"):
            roots.append((f"{host.get('repo', '')}/{origin}", origin))
        elif env.get(origin):
            roots.append((env[origin].replace("\\", "/").rstrip("/"), origin))
    if component and not any(env.get(o) for o in origins):
        roots.append((f"{oneapi_root(host)}/{component}/latest", "oneAPI layout; source setvars.sh"))
    return roots


def candidate_files(host: dict) -> list[str]:
    """Every file the probe reads: library markers and the TLA2TOOLS jar."""
    files = [f"{root}/{m}" for lib in LIBRARIES for root, _ in library_roots(host, lib) for m in lib[4]]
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
        t = tools.get(exe)
        if t is None:
            why.append(f"{exe} not on PATH")
            continue
        version = parse_version(t.get("output", ""))
        ok, reason = meets(version, constraint.format(**pins), t.get("output", ""))
        if ok:
            return Row(need, item, True, version or "?", t.get("path", exe), source, exe)
        why.append(f"{exe} {reason}")
    return Row(need, item, False, "-", "; ".join(why), source)


def evaluate(host: dict) -> list[Row]:
    """The rows of a probed (or recorded) host."""
    os_name, arch = host.get("os", "?"), str(host.get("arch", "?"))
    flags = set(host.get("cpu_flags", []))
    linux = os_name == "Linux" and arch.lower() in ("x86_64", "amd64")
    py = host.get("python", "")
    ram, disk = host.get("ram_bytes"), host.get("disk_free_bytes")
    rows = [
        Row("T0", "Linux x86-64 host", linux, "-", f"{os_name} {arch}", f"{T0}:17,28"),
        Row("info", "cpu", None, "-", f"{host.get('cpu_model') or '?'}; {' '.join(sorted(flags)) or 'no ISA flags'}", ""),
        Row("T0", "avx2", "avx2" in flags, "-", "in cpu flags" if "avx2" in flags else "not in cpu flags",
            f"{CI}:326,429,540 (bazel test --cpu=avx2)"),
        Row("later", "avx512f", "avx512f" in flags, "-", "in cpu flags" if "avx512f" in flags else "not in cpu flags",
            "dev/rust-migration/tracers/T2.md:12 (tiers SSE2, AVX2, AVX-512)"),
        Row("info", "cores (logical)", None, str(host.get("cores", "?")), "", ""),
        Row("info", "RAM", None, f"{ram / 2**30:.1f} GiB" if ram else "?", "", ""),
        Row("info", "free disk", None, f"{disk / 2**30:.1f} GiB" if disk else "?", host.get("repo", ""), ""),
    ]
    ok, why = meets(py, ">=3.11")
    rows.append(Row("T0", "python >= 3.11", ok, py or "?", host.get("python_path", "") if ok else why, "AGENTS.md:101",
                    "python"))
    rows += [_tool_row(host, *t) for t in TOOLS]
    files = host.get("files", {})
    for lib in LIBRARIES:
        item, need, _, _, markers, source = lib
        hit = next(((root, origin, m) for root, origin in library_roots(host, lib) for m in markers
                    if f"{root}/{m}" in files), None)
        if hit:
            root, origin, m = hit
            rows.append(Row(need, item, True, header_version(item, files[f"{root}/{m}"]) or "?", f"{root} ({origin})",
                            source, item.split()[0]))
        else:
            tried = ", ".join(origin for _, origin in library_roots(host, lib)) or "no root"
            rows.append(Row(need, item, False, "-", f"not found ({tried})", source))
    jar = host.get("env", {}).get("TLA2TOOLS", "")
    rows.append(Row("later", "TLA2TOOLS (tla2tools.jar)", bool(jar) and jar in files, "-",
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


def _run(path: str, args: list[str], timeout: int = 300) -> str:
    """stdout and stderr of a version command; bazelisk named bazel may first fetch the pinned Bazel."""
    try:
        proc = subprocess.run([path, *args], cwd=REPO, capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return f"error: {e}"
    return (proc.stdout + proc.stderr).decode("utf-8", "replace")


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")[:65536] if Path(path).is_file() else ""
    except OSError:
        return ""


def _cpu() -> tuple[str, list[str]]:
    """(model, ISA flags of ISA) of this host's CPU."""
    model, flags = platform.processor(), set()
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
    elif sys.platform == "darwin":
        model = _run("sysctl", ["-n", "machdep.cpu.brand_string"], 10).strip() or model
        text = _run("sysctl", ["-n", "machdep.cpu.features", "machdep.cpu.leaf7_features"], 10)
        flags = {w.lower().replace(".", "_") for w in text.split()}
    return model, sorted(flags & set(ISA))


def _ram() -> int | None:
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
    if sys.platform == "darwin":
        out = _run("sysctl", ["-n", "hw.memsize"], 10).strip()
        return int(out) if out.isdigit() else None
    return None


def probe() -> dict:
    """Raw facts of this host, in the form a fixture's host.toml records."""
    model, flags = _cpu()
    host = {
        "os": platform.system(), "arch": platform.machine(), "cpu_model": model, "cpu_flags": flags,
        "cores": os.cpu_count(), "ram_bytes": _ram(), "disk_free_bytes": shutil.disk_usage(REPO).free,
        "python": platform.python_version(), "python_path": sys.executable, "repo": REPO.as_posix(),
        "bazelversion": _read(str(REPO / ".bazelversion")).strip(),
        "lean_toolchain": _read(str(REPO / "dev/formal/lean/lean-toolchain")).strip(),
        "env": {k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)},
    }
    # Only version headers are read; other markers (a jar, a header without suffix) just exist.
    host["files"] = {f: _read(f) if f.endswith(".h") else "" for f in candidate_files(host) if Path(f).is_file()}
    host["tools"] = {}
    for _, _, alternatives, _ in TOOLS:
        for exe, args, _ in alternatives:
            path = shutil.which(exe)
            if path and exe not in host["tools"]:
                host["tools"][exe] = {"path": path, "output": _run(path, args) if args else ""}
    return host


def results_entry(host: dict, rows: list[Row], code: int) -> dict:
    """The data and toolchain of the preflight's entry in the T0 results JSON."""
    toolchain = {r.name: r.version for r in rows if r.ok and r.name and r.version not in ("-", "?", "")}
    facts = {k: host.get(k) for k in ("os", "arch", "cpu_model", "cpu_flags", "cores", "ram_bytes", "disk_free_bytes")}
    return {"exit_code": code, "toolchain": toolchain,
            "data": {"host": facts, "rows": [asdict(r) for r in rows],
                     "missing": [r.item for r in rows if r.need == "T0" and not r.ok]}}
