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
"""Rust link (T1): the rules x build --rust and x test --rust apply; fixtures replay recorded tool output.

The Rust object defines exactly the functions rust/ffi/include/onedal_rs.h declares, each hidden,
references no undefined symbol, holds no runtime name and no landing pads (t1.object_problems);
libonedal_core.so holds each declared function as a LOCAL FUNC of .symtab and exports none
(t1.shared_problems); libonedal_core.a adds exactly those functions to the baseline's defined globals
(artifacts.compare, static_added) and one member (t1.member_problems); all of it in every build, the
object of each having the bytes of build 1's Make object (t1.builds_problems); a failed binutils query
fails the gate (t1.tool); a build of one flag value leaves every file of the other's release tree
as it was (t1.tree_digests, t1.untouched_problems), and Make stops with its refusal of that variable
when RUST_BACKEND=yes is given a WORKDIR or RELEASEDIR (t1.REFUSALS, t1.refusal_problems); a consumer
exits 0 and prints its line (t1.run_problems);
runs without the Rust backend find only failing Rust tools that log their calls (t1.no_rust_env,
t1.ran_problems); rustc is the pinned one (t1.channel, t1.rustc_problems); the user library's native
libraries come from rustc (t1.native_libs).
"""

import os
import sys
import tomllib

from xlib import artifacts, t1
from xlib.core import GateError

# Inputs are built libraries and consumer runs, which only x build --rust and x test --rust have.
TREE_CHECK = False
RUNS_IN = "x build --rust and x test --rust, on a host with the pinned Rust"


def run(ctx):
    if not ctx.fixture:
        return []
    inputs = tomllib.loads((ctx.case / "inputs.toml").read_text(encoding="utf-8"))
    want = inputs.get("declared", [])
    out = []
    if "header" in inputs and t1.declared(inputs["header"]) != want:
        out.append(f"header declares {t1.declared(inputs['header'])}, not {want}")
    for name, o in sorted(inputs.get("object", {}).items()):
        out += t1.object_problems(f"object {name}", o["symtab"], o.get("sections", ""), want)
    for name, s in sorted(inputs.get("shared", {}).items()):
        problems, offsets = t1.shared_problems(f"shared {name}", s["symtab"], want)
        out += problems
        if "offsets" in s and offsets != s["offsets"]:
            out.append(f"shared {name}: offsets {offsets}, recorded {s['offsets']}")
    for name, a in sorted(inputs.get("archive", {}).items()):
        lib, sizes = t1.CORE_ARCHIVE, {"normalized_bytes": 1, "file_bytes": 1, "file_sha256": "-"}
        base = {"links": {}, "shared": {}, "static": {lib: {**sizes, **a["base"]}}}
        cand = {"links": {}, "shared": {}, "static": {lib: {**sizes, "global_symbols": len(a["symbols"])}}}
        out += artifacts.compare(f"archive {name}", base, cand, {}, {}, 0, {lib: a["symbols"]},
                                 {lib: [f"{s} T" for s in want]})[0]
        out += t1.member_problems(f"archive {name}", a["base"]["members"], a["members"])
    for name, r in sorted(inputs.get("run", {}).items()):
        out += t1.run_problems(f"run {name}", r.get("exit_code"), r.get("output", ""), r.get("expect", ""))
    if "build" in inputs:
        out += t1.builds_problems(inputs["build"], want, inputs["base_members"])
    for code in inputs.get("tool_exits", []):
        try:
            t1.tool([sys.executable, "-c", f"raise SystemExit({int(code)})"])
        except GateError as e:
            out.append(f"tool exit {code}: {e}")
    for name, e in sorted(inputs.get("env", {}).items()):
        stubs = ctx.case / f"stubs-{name}"
        env = t1.no_rust_env({**e.get("vars", {}), "PATH": os.pathsep.join(e["path"])}, stubs)
        if env["PATH"].split(os.pathsep) != [str(stubs), *e["path"]]:
            out.append(f"env {name}: PATH {env['PATH']!r}, not the stubs before {e['path']}")
        out += [f"env {name}: no stub {t}" for t in t1.RUST_TOOLS if not (stubs / t).is_file()]
        if sorted(set(env) - {"PATH"}) != sorted(e["kept"]):
            out.append(f"env {name}: kept variables {sorted(set(env) - {'PATH'})}, not {sorted(e['kept'])}")
    for d in inputs.get("ran", []):
        out += t1.ran_problems(ctx.case / d)
    for name, r in sorted(inputs.get("refusal", {}).items()):
        out += t1.refusal_problems(f"refusal {name}", r["variable"], r.get("exit_code"), r.get("output", ""))
    for name, u in sorted(inputs.get("untouched", {}).items()):
        out += t1.untouched_problems(name, u["before"], u["after"])
    for name, want_digests in sorted(inputs.get("tree", {}).items()):
        if t1.tree_digests(ctx.case / name) != want_digests:
            out.append(f"tree {name}: {t1.tree_digests(ctx.case / name)}, not {want_digests}")
    for name, r in sorted(inputs.get("rustc", {}).items()):
        out += t1.rustc_problems(r["pin"], r.get("exit_code"), r.get("output", ""))
    for name, t in sorted(inputs.get("toolchain", {}).items()):
        try:
            got = t1.channel(t["text"])
        except GateError as e:
            got = str(e)
        if got != t["pin"]:
            out.append(f"toolchain {name}: {got}, not {t['pin']}")
    for name, n in sorted(inputs.get("native", {}).items()):
        if t1.native_libs(n["output"]) != n["libs"]:
            out.append(f"native {name}: {t1.native_libs(n['output'])}, not {n['libs']}")
    return out
