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
"""Pin (E1): merged PRs are ancestors of the pin; applied open PRs are patch-equivalent."""

import re

from xlib.core import PIN, git, git_ok

STATES = ("merged", "open")
BLOB = re.compile(r"^[0-9a-f]{7,40}$")
APPLIED = ("full", "partial", "no")


def _blob_now(ctx, path):
    if not ctx.exists(path):
        return None
    return git("hash-object", "--no-filters", "--", str(ctx.path(path)), cwd=ctx.repo).strip()


def _blob_in_history(ctx, path, prefix, pin):
    if ctx.fixture:
        return False
    for commit in git("log", "--format=%H", f"{pin}..HEAD", "--", path, cwd=ctx.repo).split():
        blob = git("rev-parse", "--verify", "-q", f"{commit}:{path}", cwd=ctx.repo, check=False).strip()
        if blob.startswith(prefix):
            return True
    return False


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
            if not path or not BLOB.match(pre) or not BLOB.match(post) or post.strip("0") == "":
                errors.append(f"{where}: {path or '(no path)'}: pre and post must be blob ids of 7 to 40 hex digits "
                              "(pre all zeros for a new file; post not)")
                continue
            base_blob = git("rev-parse", "--verify", "-q", f"{pin}:{path}", cwd=ctx.repo, check=False).strip()
            if (pre.strip("0") == "" and base_blob) or (pre.strip("0") and not base_blob.startswith(pre)):
                errors.append(f"{where}: {path} at the pin is {base_blob[:11] or 'absent'}, PR pre-image is {pre}")
            want = f.get("mode", "100644")
            if ctx.exists(path) and ctx.mode(path) != want:
                errors.append(f"{where}: {path} has mode {ctx.mode(path)}, the PR post-image mode is {want}")
            now = _blob_now(ctx, path)
            if not (now and now.startswith(post)) and not _blob_in_history(ctx, path, post, pin):
                errors.append(f"{where}: {path} never had the PR post-image blob {post} (now {(now or 'absent')[:11]})")
    return errors
