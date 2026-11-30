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
"""Results JSON (T0): every dev/gates/results/*.json names, per entry, its gate, status, SHA, toolchain and exit code.

The status is passed (exit 0), failed or started (exit 1: a run that stopped before its outcome).
"""

import json
import re

from xlib.results import RESULTS, STATUSES

SHA = re.compile(r"[0-9a-f]{40}")


def _entry_problems(where: str, e) -> list[str]:
    if not isinstance(e, dict):
        return [f"{where}: an entry must be an object"]
    out = []
    if not (isinstance(e.get("gate"), str) and e["gate"].strip()):
        out.append(f"{where}: no gate")
    if not (isinstance(e.get("sha"), str) and SHA.fullmatch(e["sha"])):
        out.append(f"{where}: sha must be a full commit SHA, not {e.get('sha')!r}")
    tc = e.get("toolchain")
    if not (isinstance(tc, dict) and tc and all(isinstance(k, str) and isinstance(v, str) and v for k, v in tc.items())):
        out.append(f"{where}: toolchain must map each tool to its version")
    if not (isinstance(e.get("exit_code"), int) and not isinstance(e.get("exit_code"), bool) and e["exit_code"] in (0, 1)):
        out.append(f"{where}: exit_code must be 0 or 1, not {e.get('exit_code')!r}")
    if not isinstance(e.get("dirty"), bool):
        out.append(f"{where}: dirty must be true or false")
    if e.get("status") not in STATUSES:
        out.append(f"{where}: status must be one of {', '.join(STATUSES)}, not {e.get('status')!r}")
    elif e.get("exit_code") in (0, 1) and (e["exit_code"] == 0) != (e["status"] == "passed"):
        out.append(f"{where}: status {e['status']} with exit_code {e['exit_code']}; exit 0 is passed and only passed")
    return out


def run(ctx):
    errors = []
    for f in [f for f in ctx.files() if f.startswith(f"{RESULTS}/")]:
        if not f.endswith(".json"):
            errors.append(f"{f}: only <tracer or slice>.json files belong in {RESULTS}")
            continue
        try:
            doc = json.loads(ctx.text(f))
        except json.JSONDecodeError as e:
            errors.append(f"{f}: not JSON ({e})")
            continue
        stem = f.rsplit("/", 1)[-1][:-5]
        if not isinstance(doc, dict) or doc.get("name") != stem or not isinstance(doc.get("entries"), list):
            errors.append(f"{f}: must be an object with name {stem!r} and an entries list")
            continue
        if not doc["entries"]:
            errors.append(f"{f}: no entries")
        gates = [e.get("gate") for e in doc["entries"] if isinstance(e, dict)]
        errors += [f"{f}: two entries for gate {g!r}" for g in sorted({g for g in gates if gates.count(g) > 1})]
        for i, e in enumerate(doc["entries"]):
            errors += _entry_problems(f"{f} entry {i} ({e.get('gate') if isinstance(e, dict) else '?'})", e)
    return errors
