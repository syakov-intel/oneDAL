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
"""Pin (E1): merged PRs are ancestors of the pin; applied PR files hold the post-image or record a deviation; the baseline's cpp/ is the pin's plus each [[deviation]].

An applied file has the PR pre-image at the pin and had the post-image blob with its mode (`mode`, default
100644) in the work tree or a commit after the pin. The work tree must still hold that post-image, or the
file records its deviation: `now`, the blob it holds instead (same mode), and `deviation`, the reason.

A [[deviation]] is a change to the pinned sources that no PR import brings: one commit whose only parent
is the pin, merged so HEAD descends from it, with its subject, branch, what, why and drop (when it goes).
Its files are exactly the paths the commit changes, each with the pre blob (all zeros: new), post blob
and post mode of the commit. The T0 baseline measures the pin plus the deviations: its commit (`sha` of
dev/gates/baselines/T0.json) descends from each, holds each post-image as a tree entry of that mode (a
symlink is mode 120000), and differs from the pin under cpp/ in their files only. Later work may change
cpp/ (T4a); x build compares it with the baseline. A fixture with deviations has a git/ repository.
"""

import json
import re

from xlib.artifacts import BASELINE
from xlib.core import PIN, git, git_ok, normalize

STATES = ("merged", "open")
BLOB = re.compile(r"^[0-9a-f]{7,40}$")
APPLIED = ("full", "partial", "no")
SHA = re.compile(r"[0-9a-f]{40}")
PINNED = "cpp/"  # the pinned sources the baseline measures with only recorded deviations
DEVIATION_TEXT = ("branch", "subject", "what", "why", "drop")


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
    return errors + _deviations(ctx, data.get("deviation", []), pin)


def _commit_files(ctx, pin, commit):
    """path -> (status, old blob, new blob, new mode) of the paths commit changes against the pin."""
    out = {}
    for line in git("diff-tree", "-r", "--no-renames", pin, commit, cwd=ctx.repo).splitlines():
        meta, _, path = line.partition("\t")
        w = meta.lstrip(":").split()
        if len(w) == 5 and path:
            out[path] = (w[4][0], w[2], w[3], w[1])
    return out


def _entry(ctx, commit, path):
    """(mode, blob) of path's tree entry in commit (a symlink is mode 120000); None if absent."""
    w = git("ls-tree", commit, "--", path, cwd=ctx.repo).split()
    return (w[0], w[2]) if len(w) >= 3 else None


def _deviation(ctx, dv, pin, measured) -> tuple[list[str], set[str]]:
    """(errors, paths) of one [[deviation]]: its commit and record against git, its post-images in the
    measured commit (the baseline's)."""
    commit = dv.get("commit") if isinstance(dv, dict) else None
    if not (isinstance(commit, str) and SHA.fullmatch(commit) and git_ok("cat-file", "-e", f"{commit}^{{commit}}",
                                                                          cwd=ctx.repo)):
        return [f"{PIN}: [[deviation]] commit {commit!r} is not the full SHA of a commit in this repository"], set()
    where, errors = f"deviation {commit[:12]}", []
    errors += [f"{where}: {k} must be a non-empty string" for k in DEVIATION_TEXT
               if not (isinstance(dv.get(k), str) and dv[k].strip())]
    parents = git("rev-list", "--parents", "-n", "1", commit, cwd=ctx.repo).split()[1:]
    if parents != [pin]:
        errors.append(f"{where}: its parents are {', '.join(p[:12] for p in parents) or 'none'}, not the pin "
                      f"{pin[:12]} alone; a deviation is one commit on the pin")
    subject = git("log", "-1", "--format=%s", commit, cwd=ctx.repo).strip()
    if isinstance(dv.get("subject"), str) and dv["subject"] != subject:
        errors.append(f"{where}: subject {dv['subject']!r} is not the commit's, {subject!r}")
    for rev, name in (("HEAD", "HEAD"), (measured, f"the baseline {measured[:12]}")):
        if not git_ok("merge-base", "--is-ancestor", commit, rev, cwd=ctx.repo):
            errors.append(f"{where}: {name} does not descend from it; merge it, so the commit stays the one recorded")
    files = dv.get("files")
    if not (isinstance(files, list) and files and all(isinstance(f, dict) and isinstance(f.get("path"), str)
                                                      for f in files)):
        return errors + [f"{where}: files must list each changed path with pre and post blobs"], set()
    paths = [f["path"] for f in files]
    have = _commit_files(ctx, pin, commit)
    if sorted(paths) != sorted(have):
        errors.append(f"{where}: files lists {', '.join(sorted(paths))}; the commit changes "
                      f"{', '.join(sorted(have)) or 'nothing'}")
    for f in files:
        path, pre, post, mode = f["path"], f.get("pre", ""), f.get("post", ""), f.get("mode", "100644")
        if not (isinstance(pre, str) and BLOB.match(pre) and isinstance(post, str) and BLOB.match(post)
                and post.strip("0")):
            errors.append(f"{where}: {path}: pre and post must be blob ids of 7 to 40 hex digits "
                          "(pre all zeros for a new file; post not)")
            continue
        if path in have:
            _, old, new, new_mode = have[path]
            for name, rec, real in (("pre", pre, old), ("post", post, new)):
                if not (real.startswith(rec) if real.strip("0") else rec.strip("0") == ""):
                    errors.append(f"{where}: {path}: {name} {rec} is not the commit's {name}-image {real[:11]}")
            if mode != new_mode:
                errors.append(f"{where}: {path}: mode {mode} is not the commit's {new_mode}")
        held = _entry(ctx, measured, path)
        if not _holds(held, mode, post):
            got = f"{held[1][:11]} mode {held[0]}" if held else "absent"
            errors.append(f"{where}: {path} at the baseline {measured[:12]} is {got}, not the deviation's "
                          f"post-image {post} with mode {mode}")
    return errors, set(paths)


def _measured(ctx) -> tuple[str | None, str | None]:
    """(the commit the T0 baseline measured, None) or (None, why there is none)."""
    if not ctx.exists(BASELINE):
        return None, None
    try:
        sha = json.loads(ctx.text(BASELINE)).get("sha")
    except (json.JSONDecodeError, AttributeError):
        sha = None
    if not (isinstance(sha, str) and SHA.fullmatch(sha) and git_ok("cat-file", "-e", f"{sha}^{{commit}}", cwd=ctx.repo)):
        return None, f"{BASELINE}: sha {sha!r} is not the full SHA of a commit in this repository"
    return sha, None


def _deviations(ctx, deviations, pin) -> list[str]:
    """Each [[deviation]] (_deviation), then every file of cpp/ in which the baseline's commit differs
    from the pin is one of theirs."""
    if not isinstance(deviations, list) or not all(isinstance(d, dict) for d in deviations):
        return [f"{PIN}: deviation must be an array of tables"]
    if ctx.fixture and ctx.repo_head is None:
        return [f"{PIN}: a fixture with [[deviation]] needs a git/ repository"] if deviations else []
    measured, why = _measured(ctx)
    if measured is None:
        return [why] if why else ([f"{PIN}: [[deviation]] entries need {BASELINE}, whose commit holds them"]
                                  if deviations else [])
    errors, listed = [], {}
    for dv in deviations:
        e, paths = _deviation(ctx, dv, pin, measured)
        errors += e
        for p in sorted(paths & set(listed)):
            errors.append(f"{PIN}: {p} is a file of deviations {listed[p][:12]} and {dv['commit'][:12]}")
        listed.update({p: dv["commit"] for p in paths})
    changed = git("diff", "--name-only", "--no-renames", "-z", pin, measured, "--", PINNED, cwd=ctx.repo).split("\0")
    errors += [f"{p} differs from the pin {pin[:12]} at the baseline {measured[:12]}, and no [[deviation]] lists it"
               for p in sorted(set(changed) - {""}) if p not in listed]
    return errors
