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
"""Pin (E1): merged PRs are ancestors of the pin; applied PR files hold the post-image or record a deviation.

An applied file has the PR pre-image at the pin and had the post-image blob with its mode (`mode`, default
100644) in the work tree or a commit after the pin. The work tree must still hold that post-image, or the
file records its deviation: `now`, the blob it holds instead (same mode), and `deviation`, the reason.
"""

import re

from xlib.core import PIN, git, git_ok, normalize

STATES = ("merged", "open")
BLOB = re.compile(r"^[0-9a-f]{7,40}$")
APPLIED = ("full", "partial", "no")


def _now(ctx, path):
    """(mode, blob) of path in the work tree; None if absent."""
    if not ctx.exists(path):
        return None
    return ctx.mode(path), git("hash-object", "--no-filters", "--", str(ctx.path(path)), cwd=ctx.repo).strip()


def _holds(now, mode, blob):
    """The work-tree (mode, blob) now is mode and the blob with this (abbreviated) id."""
    return now is not None and now[0] == mode and now[1].startswith(blob)


def _history(ctx, path, pin):
    """(mode, blob) of path in each commit after the pin; a fixture lists them in history.txt as `<mode> <blob> <path>`."""
    if ctx.fixture:
        listing = ctx.case / "history.txt"
        lines = normalize(listing.read_text(encoding="utf-8")).splitlines() if listing.exists() else []
        return [(w[0], w[1]) for line in lines if len(w := line.split(None, 2)) == 3 and w[2] == path]
    entries = []
    for commit in git("log", "--format=%H", f"{pin}..HEAD", "--", path, cwd=ctx.repo).split():
        w = git("ls-tree", commit, "--", path, cwd=ctx.repo).split()
        if len(w) >= 3:
            entries.append((w[0], w[2]))
    return entries


def run(ctx):
    data = ctx.toml(PIN)
    pin = data.get("pin", {}).get("sha", "")
    errors = []
    if not re.fullmatch(r"[0-9a-f]{40}", pin) or not git_ok("cat-file", "-e", f"{pin}^{{commit}}", cwd=ctx.repo):
        return [f"{PIN}: pin sha {pin!r} is not a commit in this repository"]
    if not ctx.fixture and not git_ok("merge-base", "--is-ancestor", pin, "HEAD", cwd=ctx.repo):
        errors.append(f"HEAD does not descend from the pin {pin[:12]}")
    prs = data.get("pr", [])
    if not prs:
        errors.append(f"{PIN}: no [[pr]] entries")
    for pr in prs:
        num, state = pr.get("number"), pr.get("state")
        where = f"PR {num}"
        if state not in STATES:
            errors.append(f"{where}: state must be one of {STATES}")
            continue
        if state == "merged":
            sha = pr.get("merge_sha", "")
            if not re.fullmatch(r"[0-9a-f]{40}", sha):
                errors.append(f"{where}: merged PR needs a full merge_sha")
            elif not git_ok("merge-base", "--is-ancestor", sha, pin, cwd=ctx.repo):
                errors.append(f"{where}: merge_sha {sha[:12]} is not an ancestor of the pin {pin[:12]}")
            elif f"(#{num})" not in git("log", "-1", "--format=%s", sha, cwd=ctx.repo):
                errors.append(f"{where}: the subject of merge_sha {sha[:12]} does not name (#{num})")
            continue
        applied = pr.get("applied", "no")
        if applied not in APPLIED:
            errors.append(f"{where}: applied must be one of {APPLIED}")
            continue
        if applied != "no" and not pr.get("files"):
            errors.append(f"{where}: an applied PR lists its files with pre and post blobs")
        for f in pr.get("files", []):
            path, pre, post = f.get("path", ""), f.get("pre", ""), f.get("post", "")
            dev, why = f.get("now"), f.get("deviation")
            if not path or not BLOB.match(pre) or not BLOB.match(post) or post.strip("0") == "":
                errors.append(f"{where}: {path or '(no path)'}: pre and post must be blob ids of 7 to 40 hex digits "
                              "(pre all zeros for a new file; post not)")
                continue
            if (dev, why) != (None, None) and not (isinstance(dev, str) and BLOB.match(dev) and dev.strip("0")
                                                   and isinstance(why, str) and why.strip()):
                errors.append(f"{where}: {path}: a deviation records now (a blob id of 7 to 40 hex digits) "
                              "and deviation (its reason) together")
                continue
            base_blob = git("rev-parse", "--verify", "-q", f"{pin}:{path}", cwd=ctx.repo, check=False).strip()
            if (pre.strip("0") == "" and base_blob) or (pre.strip("0") and not base_blob.startswith(pre)):
                errors.append(f"{where}: {path} at the pin is {base_blob[:11] or 'absent'}, PR pre-image is {pre}")
            # The post-image is a blob and a mode together, in the work tree or a commit after the pin.
            want, now = f.get("mode", "100644"), _now(ctx, path)
            seen = ([now] if now else []) + _history(ctx, path, pin)
            got = f"{now[1][:11]} mode {now[0]}" if now else "absent"
            if not any(mode == want and blob.startswith(post) for mode, blob in seen):
                errors.append(f"{where}: {path} never had the PR post-image blob {post} with mode {want} (now {got})")
                continue
            if dev is None and not _holds(now, want, post):
                errors.append(f"{where}: {path} is {got}, not the PR post-image {post} with mode {want}; "
                              "record now and deviation")
            elif dev is not None and _holds(now, want, post):
                errors.append(f"{where}: {path} is the PR post-image again; drop its now and deviation")
            elif dev is not None and not _holds(now, want, dev):
                errors.append(f"{where}: {path} is {got}, not its recorded deviation {dev} with mode {want}")
    return errors
