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
"""Identity with the T0 baseline (T0): the rules x build applies to a build; fixtures replay recorded builds.

A build equals the baseline when the library set, symlinks, SONAME, DT_NEEDED, RUNPATH, RPATH,
version definitions and needs and the full export list are the same, the normalized size is within
`[stages.S1].size_growth_pct`, the mean clean build time within `build_time_growth_pct`, and abidiff
of the baseline corpus against the library exits 0 (xlib/artifacts.py, xlib/t0.py). Two clean builds
of one tree (rebuild.json) must also agree, with no normalized size changed either way.
"""

import json
import tomllib

from xlib import artifacts, t0

# Inputs are a build and a baseline, which only x build has; a fixture case records both.
TREE_CHECK = False
RUNS_IN = "x build, on the T0 host"


def run(ctx):
    if not ctx.fixture:
        return []
    case = ctx.case
    base = json.loads((case / "baseline.json").read_text(encoding="utf-8"))
    cand = json.loads((case / "candidate.json").read_text(encoding="utf-8"))
    budget = tomllib.loads((case / "budget.toml").read_text(encoding="utf-8"))
    problems = []
    for t in sorted(base["trees"]):
        p, _ = artifacts.compare(t, base["trees"][t], cand["trees"][t], base["exports"][t], cand["exports"][t],
                                 budget.get("size_growth_pct"))
        problems += p
        bt = artifacts.build_time_problem(t, base["build_wall_s"][t], cand["build_wall_s"][t],
                                          budget.get("build_time_growth_pct"))
        problems += [bt] if bt else []
    if (case / "rebuild.json").exists():
        again = json.loads((case / "rebuild.json").read_text(encoding="utf-8"))
        for t in sorted(cand["trees"]):
            problems += t0.reproducibility_problems(f"{t} 1 vs 2", (cand["trees"][t], cand["exports"][t]),
                                                    (again["trees"][t], again["exports"][t]))[0]
    for lib, status in sorted(cand.get("abidiff", {}).items()):
        p = t0.abi_problem(f"baseline {lib}", status, "Functions changes summary: 0 Removed, 1 Added")
        problems += [p] if p else []
    return problems
