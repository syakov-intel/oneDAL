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
"""Regenerate dev/gates/reuse-inventory.md from the commit pinned in dev/gates/pin.toml.

    python dev/gates/tools/reuse_inventory.py           # print
    python dev/gates/tools/reuse_inventory.py --write   # update the committed file
    python dev/gates/tools/reuse_inventory.py --sha SHA # another commit
"""

import argparse
import sys
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("dev/gates/tools/reuse_inventory.py needs Python 3.11 or newer (tomllib)")
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xlib.core import REPO, Ctx  # noqa: E402
from xlib.inventory import OUTPUT, generate  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sha", help="commit to read (default: the pin)")
    ap.add_argument("--write", action="store_true", help=f"write {OUTPUT}")
    args = ap.parse_args()
    text = generate(REPO, args.sha or Ctx(root=REPO).pin_sha())
    if args.write:
        (REPO / OUTPUT).write_text(text + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {OUTPUT}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
