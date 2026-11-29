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
"""Baseline (T0): dev/gates/baselines/T0.json and its export lists and ABI files agree, as x build wrote them.

Each shared library of each tree has `T0/<tree>/<lib>.exports` with the manifest's count and sha256,
each static one the count and sha256 of its global symbols, each Make shared library a
`T0/abi/<lib>.abi`, and no other file is in T0/. Inactive without T0.json.
"""

import json

from xlib.artifacts import BASELINE, BASELINE_DIR, sha256_lines

TREES = ("make", "bazel")
KEYS = ("soname", "needed", "export_count", "exports_sha256", "normalized_bytes", "file_bytes", "file_sha256")
STATIC_KEYS = ("global_symbols", "global_symbols_sha256", "normalized_bytes", "file_bytes", "file_sha256")


def run(ctx):
    if not ctx.exists(BASELINE):
        return []
    try:
        manifest = json.loads(ctx.text(BASELINE))
    except json.JSONDecodeError as e:
        return [f"{BASELINE}: not JSON ({e})"]
    errors, expected = [], set()
    if not isinstance(manifest.get("sha"), str) or len(manifest["sha"]) != 40:
        errors.append(f"{BASELINE}: sha must be the full SHA of the measured commit")
    for t in TREES:
        tree = manifest.get("trees", {}).get(t)
        for lib, facts in sorted((tree or {}).get("static", {}).items()):
            errors += [f"{BASELINE}: {t}/{lib} has no {k}" for k in STATIC_KEYS if k not in facts]
        walls = manifest.get("build_wall_s", {}).get(t)
        if not isinstance(tree, dict) or not tree.get("shared"):
            errors.append(f"{BASELINE}: trees.{t} lists no shared library")
            continue
        if not (isinstance(walls, list) and walls and all(isinstance(w, (int, float)) for w in walls)):
            errors.append(f"{BASELINE}: build_wall_s.{t} must list the clean build times")
        for lib, facts in sorted(tree["shared"].items()):
            errors += [f"{BASELINE}: {t}/{lib} has no {k}" for k in KEYS if k not in facts]
            rel = f"{BASELINE_DIR}/{t}/{lib}.exports"
            expected.add(rel)
            if not ctx.exists(rel):
                errors.append(f"{rel} is missing")
                continue
            lines = ctx.text(rel).splitlines()
            if lines != sorted(set(lines)):
                errors.append(f"{rel}: not sorted and unique, as x build writes it")
            if len(lines) != facts.get("export_count") or sha256_lines(lines) != facts.get("exports_sha256"):
                errors.append(f"{rel}: {len(lines)} lines, sha256 {sha256_lines(lines)}; {BASELINE} says "
                              f"{facts.get('export_count')}, {facts.get('exports_sha256')}")
            if t == "make":
                abi = f"{BASELINE_DIR}/abi/{lib}.abi"
                expected.add(abi)
                if not ctx.exists(abi):
                    errors.append(f"{abi} is missing")
                elif "<abi-corpus" not in ctx.text(abi)[:4096]:
                    errors.append(f"{abi}: not an abidw corpus")
    stray = [f for f in ctx.files() if f.startswith(f"{BASELINE_DIR}/") and f not in expected]
    errors += [f"{f}: not part of {BASELINE}" for f in stray]
    return errors
