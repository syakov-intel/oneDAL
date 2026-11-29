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
"""Comment blocks (E3): no line added or changed since the base is in a comment block over two lines.

The rule and the comment reader are upstream's `.ci/scripts/check_comment_blocks.py`, which CI runs on
commits (`.github/workflows/comment-blocks.yml`); this runs them on the work tree, untracked files included.
A renamed file is compared with its base path, as upstream's `git diff -M` does, when git sees the rename
(a fixture lists it in renames.txt as `<old> <new>`); a file without a base version counts as all changed.
"""

import importlib.util
import tempfile
from pathlib import Path

from xlib.core import REPO, GateError, git, normalize, run as git_run

SCRIPT = ".ci/scripts/check_comment_blocks.py"


def _script():
    spec = importlib.util.spec_from_file_location("check_comment_blocks", REPO / SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _changed(mod, old: str | None, new: str) -> set[int]:
    """Line numbers of new that git diff marks added or changed against old."""
    if old is None:
        return set(range(1, len(new.split("\n")) + 1))
    with tempfile.TemporaryDirectory() as tmp:
        a, b = Path(tmp, "base"), Path(tmp, "tree")
        a.write_bytes(old.encode("utf-8"))
        b.write_bytes(new.encode("utf-8"))
        proc = git_run(["git", "diff", "--no-index", "-U0", "--no-color", "--no-ext-diff", "--no-textconv",
                        str(a), str(b)], cwd=tmp, check=False)
    if proc.returncode > 1:
        raise GateError(f"git diff --no-index failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    lines: set[int] = set()
    for m in mod._HUNK.finditer(proc.stdout.decode("utf-8", "replace")):
        start = int(m.group(1))
        lines.update(range(start, start + int(m.group(2) or 1)))
    return lines


def _renames(ctx) -> dict[str, str]:
    """New path -> base path of each file renamed since the base."""
    if ctx.fixture:
        listing = ctx.case / "renames.txt"
        lines = normalize(listing.read_text(encoding="utf-8")).splitlines() if listing.exists() else []
        return {w[1]: w[0] for line in lines if len(w := line.split()) == 2}
    fields = git("diff", "-z", "-M", "--name-status", "--diff-filter=R", ctx.base_ref(), "--", cwd=ctx.root).split("\0")
    return {fields[i + 2]: fields[i + 1] for i in range(0, len(fields) - 2, 3) if fields[i].startswith("R")}


def run(ctx):
    mod = _script()
    errors, renames = [], _renames(ctx)
    for status, path in ctx.changes():
        if status == "D" or mod.marker(path) is None or not ctx.path(path).is_file():
            continue
        text = normalize(ctx.path(path).read_bytes().decode("utf-8", "replace"))
        everything = set(range(1, len(text.split("\n")) + 1))
        if not mod.long_blocks(text, path, everything):
            continue
        old = ctx.base_text(renames.get(path, path))
        for first, last, size in mod.long_blocks(text, path, _changed(mod, old, text)):
            errors.append(f"{path}:{first}-{last}: {size} comment lines; keep it to {mod.MAX_LINES} that say "
                          f"the reason, and link an issue or PR for the rest ({SCRIPT})")
    return errors
