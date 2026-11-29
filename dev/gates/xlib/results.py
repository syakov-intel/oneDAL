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
"""Results JSON (charter): one dev/gates/results/<tracer or slice>.json, one entry per gate, each with
its gate, SHA, toolchain and exit code (the T0 results check reads these keys)."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from .core import REPO, GateError, git

RESULTS = "dev/gates/results"
BASELINES = "dev/gates/baselines"


def record(name: str, gate: str, exit_code: int, toolchain: dict, data: dict | None = None,
           path: Path | None = None, repo: Path = REPO) -> Path:
    """Write the entry of gate into the results file of name (default dev/gates/results/<name>.json),
    replacing that gate's earlier entry; the SHA is HEAD, `dirty` whether tracked files other than the
    gates' own outputs (results, baselines) differ from it."""
    path = path or repo / RESULTS / f"{name}.json"
    doc = {"name": name, "entries": []}
    if path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise GateError(f"{path}: not JSON ({e}); fix or remove it") from e
        if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
            raise GateError(f"{path}: not a results file (an object with an entries list)")
    dirty = bool(git("status", "--porcelain", "--untracked-files=no", "--", ".", f":(exclude){RESULTS}",
                     f":(exclude){BASELINES}", cwd=repo).strip())
    entry = {"gate": gate, "sha": git("rev-parse", "HEAD", cwd=repo).strip(), "dirty": dirty,
             "toolchain": toolchain, "exit_code": exit_code,
             "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "data": data or {}}
    doc["entries"] = [e for e in doc["entries"] if not (isinstance(e, dict) and e.get("gate") == gate)] + [entry]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path
