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

The Rust object defines exactly the functions rust/ffi/include/onedal_rs.h declares, references no
undefined symbol, holds no runtime name and no landing pads (t1.object_problems); libonedal_core.so
holds each declared function as a LOCAL FUNC of .symtab and exports none (t1.shared_problems);
libonedal_core.a adds exactly those functions to the baseline's defined globals (artifacts.compare,
static_added) and one member (t1.member_problems); a consumer exits 0 and prints its line
(t1.run_problems); the consumers' environment has no Rust toolchain (t1.no_rust_env). x build --rust
also requires each build's Rust object, Make's and Bazel's, to have the same bytes (xlib/t0.py).
"""

import os
import tomllib

from xlib import artifacts, t1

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
    for name, e in sorted(inputs.get("env", {}).items()):
        path = os.pathsep.join(str(ctx.case / d) for d in e["path"])
        env, dropped = t1.no_rust_env({**e.get("vars", {}), "PATH": path})
        got = sorted(os.path.relpath(d, ctx.case).replace("\\", "/") for d in dropped)
        if got != sorted(e["dropped"]):
            out.append(f"env {name}: dropped {got}, not {sorted(e['dropped'])}")
        if sorted(set(env) - {"PATH"}) != sorted(e["kept"]):
            out.append(f"env {name}: kept variables {sorted(set(env) - {'PATH'})}, not {sorted(e['kept'])}")
    return out
