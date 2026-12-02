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
"""The Rust object in libonedal_core (tracer T1, ADR 0005): its rules and the steps x build --rust and
x test --rust add to x build and x test.

The rules are functions of tool output (readelf, nm, rustfmt, clippy-driver, the consumers' runs), so
the fixtures of the checks `link`, `rust_format` and `rust_lints` replay recorded output through them.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from .artifacts import BAZEL_LIBDIR, MAKE_LIBDIR, sha256_file
from .core import GateError
from .measure import capture, timed

TOOLCHAIN = "rust/rust-toolchain.toml"
CRATE_ROOT = "rust/ffi/src/lib.rs"
RUSTC_ARGS = "rust/ffi/rustc.args"
INCLUDE = "rust/ffi/include"
HEADER = f"{INCLUDE}/onedal_rs.h"
# The object each build makes from CRATE_ROOT: Make's WORKDIR for icx on lnx32e; //rust:onedal_rs, in
# the configuration the release rule's transition gives it.
OBJECTS = {"make": "__work_rust/md/lnx32e/rust/onedal_rs.o", "bazel": "bazel-out/*/bin/rust/onedal_rs.o"}
# The Make work and release directories of each flag value (makefile RUST.dirsuff); neither holds the other.
MAKE_DIRS = {False: ("__work", "__release_lnx"), True: ("__work_rust", "__release_lnx_rust")}
MAKE_LIBDIRS = {r: MAKE_LIBDIR.replace("__release_lnx/", f"{d[1]}/", 1) for r, d in MAKE_DIRS.items()}
# `make -n clean` with the flag and directories given in the environment: (variables, exits 0, a line of its
# output); a directory holds _rust exactly when the flag is on (makefile).
DIR_PROBES = [
    ({"RUST_BACKEND": "no"}, True, "./__work/md/lnx32e"),
    ({"RUST_BACKEND": "yes"}, True, "./__work_rust/md/lnx32e"),
    ({"RUST_BACKEND": "yes", "WORKDIR": "w_rust", "RELEASEDIR": "out_rust"}, True, " w_rust"),
    ({"RUST_BACKEND": "no", "WORKDIR": "w_rust"}, False, "WORKDIR=w_rust: with RUST_BACKEND=no it must not contain _rust"),
    ({"RUST_BACKEND": "yes", "RELEASEDIR": "out"}, False, "RELEASEDIR=out: with RUST_BACKEND=yes it must contain _rust"),
]
MEMBER = "onedal_rs.o"
PROBED = "onedal_rs_abi_version"  # the function the probes call
CORE_ARCHIVE = "libonedal_core.a"
CORE_SHARED = "libonedal_core.so."
THREAD_SHARED = "libonedal_thread.so."
LINK_SOURCES = "dev/gates/link"
WORK = "__work_t0/link"
STUBS = "__work_t0/no-rust"
RUST_TOOLS = ("rustc", "cargo", "rustup", "rustdoc", "rustfmt", "clippy-driver", "cargo-clippy")
# Undefined symbols the object may have: none; a kernel that needs one (abort, memcpy) adds it with a reason.
UNDEFINED_ALLOWED: tuple[str, ...] = ()
# Runtime names: panic entry, unwinder and personality, allocator shims, C++ runtime, std, alloc, and the
# fmt and panicking machinery of core, in legacy (_ZN) and v0 (_R) mangling.
RUNTIME = re.compile(r"rust_begin_unwind|rust_panic|rust_eh_personality|__rust_|__rdl_|__rg_|_Unwind_|"
                     r"personality|DW\.ref\.|__cxa_|[N_]3std[0-9]|[N_]5alloc[0-9]|[N_]4core3fmt|[N_]4core9panicking")


def channel(text: str) -> str:
    """The pinned version, `channel = "<version>"` of rust/rust-toolchain.toml."""
    m = re.search(r'^channel = "([^"]+)"$', text, re.M)
    if not m:
        raise GateError(f'{TOOLCHAIN}: no `channel = "<version>"` line')
    return m.group(1)


def declared(header: str) -> list[str]:
    """The functions rust/ffi/include/onedal_rs.h declares: the only symbols the object may define."""
    return sorted(set(re.findall(r"\b(onedal_rs_[a-z0-9_]+)\s*\(", header)))


STUB = """#!/bin/sh
echo "$0 $*" >> "{log}"
echo "x: $0 ran where no Rust toolchain may be used (dev/gates/xlib/t1.py)" >&2
exit 97
"""


def no_rust_env(environ: dict, stubs: Path) -> dict:
    """environ for a run that may use no Rust toolchain: PATH starts with stubs, a fresh directory whose
    RUST_TOOLS each log their call to stubs/ran.log and fail, and the variables that select or locate a
    toolchain (RUSTC, RUSTUP_*, CARGO*) go. The rest of PATH stays, so every other tool is still found."""
    shutil.rmtree(stubs, ignore_errors=True)
    stubs.mkdir(parents=True)
    for t in RUST_TOOLS:
        (stubs / t).write_text(STUB.format(log=stubs / "ran.log"), encoding="utf-8", newline="\n")
        (stubs / t).chmod(0o755)
    env = {k: v for k, v in environ.items() if not re.match(r"RUSTC$|RUSTUP_|CARGO", k)}
    env["PATH"] = os.pathsep.join([str(stubs)] + ([environ["PATH"]] if environ.get("PATH") else []))
    return env


def ran_problems(stubs: Path) -> list[str]:
    """Each call of a Rust tool that the stubs of no_rust_env logged."""
    log = stubs / "ran.log"
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []
    return [f"a Rust tool ran without the Rust backend: {s[:200]}" for s in lines if s.strip()]


def rust_env(environ: dict, pin: str) -> dict:
    """environ with the pinned toolchain selected for a rustup proxy, as Make and Bazel select it."""
    return {**environ, "RUSTUP_TOOLCHAIN": pin}


def parse_symtab(text: str) -> list[dict]:
    """Symbols of `readelf -sW`: value, size, type, bind, vis, ndx, name; of every table it prints."""
    out = []
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 8 and re.fullmatch(r"\d+:", f[0]):
            out.append({"value": f[1], "size": f[2], "type": f[3], "bind": f[4], "vis": f[5], "ndx": f[6],
                        "name": f[7]})
    return out


def object_problems(name: str, symtab: str, sections: str, want: list[str]) -> list[str]:
    """The object defines exactly the declared functions as globals, each a HIDDEN FUNC, references no
    undefined symbol beyond UNDEFINED_ALLOWED, holds no runtime name (RUNTIME) in any binding, and has
    no .gcc_except_table, the landing pads an unwinding panic would run."""
    syms = parse_symtab(symtab)
    if not syms:
        return [f"{name}: no symbol table"]
    out = []
    globals_ = {s["name"]: s for s in syms if s["bind"] in ("GLOBAL", "WEAK", "UNIQUE") and s["ndx"] != "UND"}
    for n in sorted(set(globals_) - set(want)):
        out.append(f"{name}: defines {n} ({globals_[n]['bind']}), not declared in {HEADER}")
    for n in sorted(set(want) - set(globals_)):
        out.append(f"{name}: does not define {n}, declared in {HEADER}")
    for n in sorted(set(want) & set(globals_)):
        if (globals_[n]["type"], globals_[n]["vis"]) != ("FUNC", "HIDDEN"):
            out.append(f"{name}: {n} is {globals_[n]['type']} {globals_[n]['vis']}, not FUNC HIDDEN")
    undefined = sorted({s["name"] for s in syms if s["ndx"] == "UND" and s["name"]} - set(UNDEFINED_ALLOWED))
    out += [f"{name}: references undefined {n}" for n in undefined]
    out += [f"{name}: runtime symbol {s['name']} ({s['bind']})" for s in syms if RUNTIME.search(s["name"])]
    if re.search(r"\]\s+\.gcc_except_table\b", sections):
        out.append(f"{name}: has .gcc_except_table (landing pads)")
    return out


def shared_problems(name: str, symtab: str, want: list[str]) -> tuple[list[str], dict[str, str]]:
    """In the linked libonedal_core.so each declared function is a LOCAL FUNC of .symtab, once, and in no
    dynamic table (a version suffix `@...` aside): present and hidden. Returns the problems and each
    one's value (its offset)."""
    syms = parse_symtab(symtab)
    out, offsets = [], {}
    for n in want:
        hits = [s for s in syms if s["name"].split("@", 1)[0] == n]
        dynamic = [s for s in hits if s["bind"] != "LOCAL"]
        local = [s for s in hits if s["bind"] == "LOCAL" and s["type"] == "FUNC" and s["ndx"] != "UND"]
        if dynamic:
            out.append(f"{name}: {n} is {dynamic[0]['bind']} {dynamic[0]['vis']}, not hidden")
        if len(local) != 1:
            out.append(f"{name}: {len(local)} LOCAL FUNC {n} in .symtab, not 1")
        else:
            offsets[n] = local[0]["value"]
    return out, offsets


def member_problems(name: str, base_members: int, members: list[str]) -> list[str]:
    """The archive has the baseline's member count plus one, the Rust object, once."""
    out = []
    if members.count(MEMBER) != 1:
        out.append(f"{name}: {members.count(MEMBER)} members {MEMBER}, not 1")
    if len(members) != base_members + 1:
        out.append(f"{name}: {len(members)} members, baseline {base_members} + 1")
    return out


def tool_problems(tool: str, exit_code: int | None, output: str) -> list[str]:
    """rustfmt --check or clippy-driver -D warnings: it ran, exited 0 and printed no warning or error."""
    if exit_code is None:
        return [f"{tool} did not run: {output.strip()[:200]}"]
    lines = [s for s in output.splitlines() if re.match(r"(warning|error)(\[|:)|Diff in ", s)]
    out = [f"{tool}: exit {exit_code}"] if exit_code != 0 else []
    return out + [f"{tool}: {s[:200]}" for s in lines[:5]]


def probe_problems(name: str, exit_code: int | None, output: str, ok: bool, text: str) -> list[str]:
    """A DIR_PROBES run exited 0 exactly when it should and printed its line."""
    out = [] if (exit_code == 0) == ok else [f"{name}: exit {exit_code}, expected {'0' if ok else 'an error'}"]
    return out + ([] if text in output else [f"{name}: no {text!r} in its output"])


def run_problems(name: str, exit_code: int | None, output: str, expect: str) -> list[str]:
    """A consumer step exited 0 and printed the expected line."""
    out = [f"{name}: exit {exit_code}: {output.strip()[-300:]}"] if exit_code != 0 else []
    if expect and expect not in output:
        out.append(f"{name}: no {expect!r} in its output")
    return out


def native_libs(output: str) -> list[str]:
    """The native libraries a staticlib needs, from `rustc --print native-static-libs`."""
    m = re.search(r"native-static-libs: (.*)$", output, re.M)
    if not m:
        raise GateError(f"rustc printed no native-static-libs: {output.strip()[:300]}")
    return m.group(1).split()


def tool(cmd: list[str]) -> str:
    """The stdout of a binutils query; GateError if it fails, so that no rule reads the output of a failed run."""
    code, out = capture(cmd, stdout_only=True)
    if code != 0:
        raise GateError(f"{' '.join(cmd)}: exit {code}: {out.strip()[:200]}")
    return out


def object_facts(repo: Path, pattern: str) -> dict:
    """sha256, readelf -sW and -SW of the one Rust object matching pattern."""
    found = sorted(repo.glob(pattern))
    if len(found) != 1:
        return {"path": pattern, "missing": f"{len(found)} files"}
    path = found[0]
    return {"path": str(path.relative_to(repo)), "sha256": sha256_file(path),
            "symtab": tool(["readelf", "-sW", str(path)]), "sections": tool(["readelf", "-SW", str(path)])}


def build_facts(repo: Path, make_libdir: Path) -> dict:
    """What the rules read of one clean build, per tree: its Rust object (object_facts), the core .so's
    `readelf -sW` and the core archive's members (`ar t`)."""
    out = {}
    for t, libdir in (("make", make_libdir), ("bazel", repo / BAZEL_LIBDIR)):
        core = library(libdir, CORE_SHARED)
        members = tool(["ar", "t", str(libdir / CORE_ARCHIVE)])
        out[t] = {"object": object_facts(repo, OBJECTS[t]),
                  "shared": {"name": core.name, "symtab": tool(["readelf", "-sW", str(core)])},
                  "members": [m for m in members.splitlines() if m.strip()]}
    return out


def builds_problems(builds: list[dict], want: list[str], base_members: dict[str, int]) -> list[str]:
    """Every build of a run, each tree: the object passes object_problems and has the bytes of build 1's
    Make object (same sources and arguments, so Bazel's too), the core .so shared_problems and the core
    archive member_problems."""
    first = builds[0].get("make", {}).get("object", {}).get("sha256") if builds else None
    out = []
    for i, b in enumerate(builds, 1):
        for t in sorted(b):
            obj, where = b[t]["object"], f"{t} {i}"
            if obj.get("missing"):
                out.append(f"{where}: {obj['missing']} {obj['path']}, not 1")
            else:
                out += object_problems(f"{where}: {obj['path']}", obj["symtab"], obj.get("sections", ""), want)
                if obj["sha256"] != first:
                    out.append(f"{where}: {obj['path']} is {obj['sha256']}, make 1's is {first}")
            out += shared_problems(f"{where}/{b[t]['shared']['name']}", b[t]["shared"]["symtab"], want)[0]
            out += member_problems(f"{where}/{CORE_ARCHIVE}", base_members[t], b[t]["members"])
    return out


def tree_digests(root: Path) -> dict[str, str]:
    """Every file of a release tree, by its path under root: sha256, or `-> target` for a symlink; {} if
    root is absent."""
    out = {}
    for p in sorted(root.rglob("*")) if root.is_dir() else []:
        if p.is_symlink():
            out[p.relative_to(root).as_posix()] = "-> " + os.readlink(p)
        elif p.is_file():
            out[p.relative_to(root).as_posix()] = sha256_file(p)
    return out


def untouched_problems(release: str, before: dict, after: dict) -> list[str]:
    """A build of one flag value leaves the release tree of the other as it found it, file by file
    (tree_digests)."""
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    if not changed:
        return []
    shown = ", ".join(changed[:5]) + (f" and {len(changed) - 5} more" if len(changed) > 5 else "")
    return [f"{release}: the build of the other flag value changed {shown}"]


def library(libdir: Path, prefix: str) -> Path:
    """The one regular file `<prefix><version>` in libdir (libonedal_core.so.4.0 at the pin)."""
    found = [p for p in sorted(libdir.glob(prefix + "*")) if not p.is_symlink()]
    if len(found) != 1:
        raise GateError(f"{libdir}: {len(found)} files {prefix}*, not 1")
    return found[0]


def lint_cmd(repo: Path, out_dir: Path) -> list[str]:
    """The build's rustc command, run by clippy-driver with every warning an error. The arguments of
    RUSTC_ARGS are passed one by one: clippy-driver does not expand an @file."""
    args = [a for a in (repo / RUSTC_ARGS).read_text(encoding="utf-8").splitlines() if a]
    return ["clippy-driver", *args, "-D", "warnings", "-o", str(out_dir / "lint.o"), CRATE_ROOT]


def rust_files(repo: Path) -> list[str]:
    """Tracked and untracked (not ignored) Rust sources."""
    code, out = capture(["git", "ls-files", "-co", "--exclude-standard", "--", "*.rs"], cwd=repo, stdout_only=True)
    if code != 0:
        raise GateError(f"git ls-files failed: {out.strip()[:200]}")
    return sorted(f for f in out.splitlines() if f.strip())


def rustc_problems(pin: str, exit_code: int | None, output: str) -> list[str]:
    """`rustc --version` ran and names the pinned version, as Make's and Bazel's checks require."""
    if exit_code == 0 and output.startswith(f"rustc {pin} "):
        return []
    return [f"rustc {pin} ({TOOLCHAIN}) needed, found: {output.strip()[:200] or 'none'}"]


def preflight(repo: Path, environ: dict) -> tuple[str, list[str]]:
    """The pinned version and the problems of this host's toolchain: rustc of that version, rustfmt and
    clippy-driver present."""
    pin = channel((repo / TOOLCHAIN).read_text(encoding="utf-8"))
    env = rust_env(environ, pin)
    code, out = capture([environ.get("RUSTC", "rustc"), "--version"], env=env)
    problems = rustc_problems(pin, code, out)
    problems += [f"{t} not found" for t in ("rustfmt", "clippy-driver") if not shutil.which(t, path=env.get("PATH"))]
    return pin, problems


def consumers(repo: Path, libdir: Path, logs: Path, full: dict, clean: dict, pin: str, offsets: dict,
              steps: list, data: dict) -> list[str]:
    """Against the release in libdir: a program and a shared library that link libonedal_core.a and call
    the Rust function (the library, declaring it without the hidden attribute, must not export it:
    shared_problems), a program that calls it inside
    a loaded libonedal_core.so at its .symtab offset, and a program with its own Rust runtime that links
    libonedal_core.a, in both link orders. Each compiles and runs without a Rust toolchain (clean),
    except the user's own Rust library, built with the pinned rustc (full)."""
    work = repo / WORK
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    src, inc = repo / LINK_SOURCES, ["-I", str(repo / INCLUDE)]
    core_a, core_so, thread_so = libdir / CORE_ARCHIVE, library(libdir, CORE_SHARED), library(libdir, THREAD_SHARED)
    problems: list[str] = []

    def step(name: str, cmd: list[str], env: dict, expect: str = "") -> str:
        log = logs / f"{name}.log"
        s = timed(name, cmd, repo, log, env=env)
        steps.append(s)
        data.setdefault("commands", []).append(s.as_dict())
        text = log.read_text(encoding="utf-8", errors="replace")
        problems.extend(run_problems(name, s.exit_code, text, expect))
        return text

    want = f"onedal_rs_abi_version {repo_version(repo)}"
    step("probe-static-build", ["cc", *inc, str(src / "probe_static.c"), str(core_a), "-o", str(work / "probe_static")],
         clean)
    step("probe-static-run", [str(work / "probe_static")], clean, want)
    user_so = work / "libuser_probe.so"
    # Declared without the header's hidden attribute: the object's own visibility keeps it unexported.
    step("probe-user-so-build", ["cc", "-fPIC", "-shared", "-DONEDAL_RS_API=", *inc, str(src / "probe_static.c"),
                                 str(core_a), "-o", str(user_so)], clean)
    if user_so.is_file():
        problems.extend(shared_problems(user_so.name, tool(["readelf", "-sW", str(user_so)]), sorted(offsets))[0])
    step("probe-shared-build", ["c++", *inc, str(src / "probe_shared.cpp"), "-ldl", "-o", str(work / "probe_shared")],
         clean)
    step("probe-shared-run", [str(work / "probe_shared"), str(thread_so), str(core_so), offsets[PROBED]], clean, want)
    out = step("user-rust-build", [full.get("RUSTC", "rustc"), "--edition=2024", "--crate-type=staticlib",
                                   "-Copt-level=2", "--print", "native-static-libs", "-o", str(work / "libuser_rs.a"),
                                   str(src / "user_rs.rs")], rust_env(full, pin))
    libs = native_libs(out) if "native-static-libs" in out else []
    user = f"user_rs_sum 55 user_rs_unwinds 1 {want}"
    for order, archives in (("user-first", [work / "libuser_rs.a", core_a]), ("core-first", [core_a, work / "libuser_rs.a"])):
        exe = work / f"user_{order}"
        step(f"user-{order}-build", ["c++", *inc, str(src / "user_main.cpp"), *map(str, archives), *libs, "-o", str(exe)],
             clean)
        step(f"user-{order}-run", [str(exe)], clean, user)
    return problems


def repo_version(repo: Path) -> str:
    """ONEDAL_RS_ABI_VERSION of the header, the value every probe expects."""
    m = re.search(r"#define ONEDAL_RS_ABI_VERSION (\d+)u", (repo / HEADER).read_text(encoding="utf-8"))
    if not m:
        raise GateError(f"{HEADER}: no ONEDAL_RS_ABI_VERSION")
    return m.group(1)
