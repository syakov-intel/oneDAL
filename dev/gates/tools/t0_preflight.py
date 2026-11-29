#!/usr/bin/env python3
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
"""Check a host for a subset of tracer T0's prerequisites: print what it has and lacks, write the T0
results entry, exit 0 only if each of these checks passes. Runs on any OS and builds nothing; its own
commands are queries: each tool's version command (bazelisk as bazel may fetch the pinned Bazel),
sysctl on macOS and, for the results entry, git HEAD and status. It lists the compilers it finds but
does not validate the one Bazel takes: that is left to T0's Bazel build and test steps (`x build`,
`x test`; stubs until T0 implements them).

    python dev/gates/tools/t0_preflight.py                    # table; entry in dev/gates/results/T0.json
    python dev/gates/tools/t0_preflight.py --results FILE     # the entry goes to FILE instead
    python dev/gates/tools/t0_preflight.py --no-results       # table only
"""

import argparse
import platform
import sys
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit(f"missing: python >= 3.11 ({platform.python_version()} < 3.11; dev/gates needs tomllib); exit 1")
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xlib import preflight, results  # noqa: E402
from xlib.core import GateError  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    out = ap.add_mutually_exclusive_group()
    out.add_argument("--results", type=Path, help="results file (default: dev/gates/results/T0.json)")
    out.add_argument("--no-results", action="store_true", help="print the table only")
    args = ap.parse_args()
    host = preflight.probe()
    code, rows = preflight.report(host, sys.stdout)
    if not args.no_results:
        entry = preflight.results_entry(host, rows, code)
        try:
            path = results.record("T0", "t0-preflight", code, entry["toolchain"], entry["data"], args.results)
        except GateError as e:
            print(f"t0_preflight: {e}", file=sys.stderr)
            return 1
        print(f"results: {path}")
    return code


if __name__ == "__main__":
    sys.exit(main())
