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
"""Cross-vendor review: run the other vendor's CLI on a diff, record the result, enforce it."""

from __future__ import annotations

import datetime
import fnmatch
import hashlib
import json
import os
import re
import shutil
import string
import subprocess
import tomllib
from pathlib import Path

from .core import REPO, GateError, git, normalize, run

CONFIG = "dev/gates/review.toml"
FORMAT = 1
VENDORS = ("anthropic", "openai")
OTHER = {"anthropic": "openai", "openai": "anthropic"}
_VENDOR_WORDS = {"anthropic": re.compile(r"claude|anthropic", re.I), "openai": re.compile(r"codex|openai|\bgpt", re.I)}
_TRAILER = re.compile(r"^co-authored-by:\s*(.+)$", re.I | re.M)
_RECORD_STRINGS = ("base_sha", "diff_sha256", "author_vendor", "reviewer_vendor", "verdict", "output")
_VERDICT = re.compile(r"^VERDICT: (AGREE|CHANGES REQUIRED)\s*$")


def config(base: str, repo: Path = REPO) -> tuple[dict, str]:
    """Reviewer config from the base commit when it has one (trusted), else from the work tree."""
    proc = run(["git", "show", f"{base}:{CONFIG}"], cwd=repo, check=False)
    if proc.returncode == 0:
        return tomllib.loads(normalize(proc.stdout.decode("utf-8"))), "base"
    return tomllib.loads(normalize((repo / CONFIG).read_text(encoding="utf-8"))), "tree"


def resolve(ref: str, repo: Path = REPO) -> str:
    return git("rev-parse", "--verify", "-q", f"{ref}^{{commit}}", cwd=repo).strip()


def scrubbed_env(patterns: list[str]) -> dict[str, str]:
    """Only the variables the reviewer CLI needs, so it sees no other credentials of the caller."""
    return {k: v for k, v in os.environ.items() if any(fnmatch.fnmatchcase(k.upper(), p.upper()) for p in patterns)}


def diff_bytes(base: str, head: str, repo: Path = REPO) -> bytes:
    args = ["git", "diff", "--binary", "--full-index", "--no-color", "--no-ext-diff", "--no-textconv",
            "--no-renames", base, head]
    return run(args, cwd=repo).stdout


def effective_author(trailers: str | None, override: str | None) -> tuple[str | None, str | None]:
    """(author, error): --author only fills in a vendor the commit trailers do not name."""
    if trailers == "mixed":
        return None, "commits name both vendors; review each vendor's commits separately"
    if trailers in VENDORS:
        if override and override != trailers:
            return None, f"commits name {trailers}; --author {override} cannot override them"
        return trailers, None
    return override, None


def diff_sha256(base: str, head: str, repo: Path = REPO) -> str:
    return hashlib.sha256(diff_bytes(base, head, repo)).hexdigest()


def author_vendor(base: str, head: str, repo: Path = REPO) -> str | None:
    """Vendor named in the Co-Authored-By trailers of base..head; 'mixed' if both, None if neither."""
    found = set()
    for msg in git("log", "--format=%B%x00", f"{base}..{head}", cwd=repo).split("\0"):
        for who in _TRAILER.findall(msg):
            found |= {v for v, rx in _VENDOR_WORDS.items() if rx.search(who)}
    if len(found) > 1:
        return "mixed"
    return found.pop() if found else None


def store(repo: Path = REPO) -> Path:
    """Record directory: $X_REVIEW_DIR, else <git dir>/x-review; never inside the work tree."""
    env = os.environ.get("X_REVIEW_DIR")
    path = Path(env) if env else Path(git("rev-parse", "--absolute-git-dir", cwd=repo).strip()) / "x-review"
    path = path.resolve()
    top = Path(git("rev-parse", "--show-toplevel", cwd=repo).strip()).resolve()
    gitdir = Path(git("rev-parse", "--absolute-git-dir", cwd=repo).strip()).resolve()
    if (path == top or top in path.parents) and not (path == gitdir or gitdir in path.parents):
        raise GateError(f"review records must live outside the reviewed tree, not in {path}")
    return path


def load_records(directory: Path) -> list[dict]:
    if not directory.is_dir():
        return []
    out = []
    for p in sorted(directory.glob("*.json")):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict) or not all(isinstance(rec.get(k), str) for k in _RECORD_STRINGS):
            continue
        rec["_file"] = p.name
        # The reviewer output the verdict was parsed from; a plain file name next to the record.
        name = str(rec.get("output") or "")
        text = directory / name if name and Path(name).name == name else None
        rec["_output"] = text.read_text(encoding="utf-8", errors="replace") if text and text.is_file() else None
        out.append(rec)
    return out


def enforce(records: list[dict], base: str, diff_sha: str, author: str | None, mode: str = "bring-up") -> list[str]:
    """Reject a missing, stale, same-vendor or unsettled record; enforced mode also needs base config."""
    if author not in VENDORS:
        return [f"author vendor is {author or 'unknown'}: name it with --author ({' or '.join(VENDORS)})"]
    for_base = [r for r in records if r.get("base_sha") == base]
    current = [r for r in for_base if r.get("diff_sha256") == diff_sha]
    if not current:
        if for_base:
            old = ", ".join(sorted({str(r.get("diff_sha256", "?"))[:12] for r in for_base}))
            return [f"stale: records for base {base[:12]} cover diff {old}, not the current diff {diff_sha[:12]}"]
        return [f"missing: no review record for base {base[:12]} and diff {diff_sha[:12]}"]
    valid = [r for r in current if r.get("format") == FORMAT]
    if not valid:
        return [f"unreadable: {', '.join(r['_file'] for r in current)} not in record format {FORMAT}"]
    mine = [r for r in valid if r.get("author_vendor") == author]
    if not mine:
        claimed = ", ".join(sorted({str(r.get("author_vendor")) for r in valid}))
        return [f"author mismatch: records name author {claimed}, the commits name {author}"]
    other = [r for r in mine if r.get("reviewer_vendor") in OTHER and r.get("reviewer_vendor") != author]
    if not other:
        return [f"same-vendor: author is {author}; no record from {OTHER[author]} for this diff"]
    # A record counts only with its reviewer output, whose last line gives the recorded verdict.
    consistent = [r for r in other if r.get("_output") is not None and parse_verdict(r["_output"]) == r.get("verdict")]
    settled = [r for r in consistent if r.get("verdict") == "AGREE"
               or (r.get("verdict") == "CHANGES REQUIRED" and written_reason(r.get("dismissal")))]
    if not settled and len(consistent) < len(other):
        r = [r for r in other if r not in consistent][-1]
        got = "is missing" if r.get("_output") is None else f"ends with verdict {parse_verdict(r['_output'])}"
        return [f"unsettled: {r['_file']} records verdict {r.get('verdict')!r}, but its output {r.get('output')!r} {got}"]
    if not settled and other[-1].get("verdict") != "CHANGES REQUIRED":
        return [f"unsettled: {OTHER[author]} gave no verdict ({other[-1].get('verdict')!r}); run the review again"]
    if not settled:
        odd = [r["_file"] for r in other if r.get("dismissal") is not None and not isinstance(r.get("dismissal"), str)]
        note = f" ({', '.join(odd)}: the dismissal is not a string)" if odd else ""
        verdict = other[-1].get("verdict")
        return [f"unsettled: {OTHER[author]} verdict is {verdict!r} and no dismissal reason is recorded{note}"]
    if mode == "enforced" and not any(r.get("config_from") == "base" for r in settled):
        return ["untrusted: in enforced mode the reviewer config must come from the base commit (config_from = base)"]
    return []


def written_reason(dismissal) -> bool:
    """A dismissal counts only as non-blank text."""
    return isinstance(dismissal, str) and bool(dismissal.strip())


def parse_verdict(output: str) -> str:
    """The verdict on the last non-empty line; a verdict quoted earlier in the output does not count."""
    lines = [line for line in output.splitlines() if line.strip()]
    m = _VERDICT.match(lines[-1]) if lines else None
    return m.group(1) if m else "UNKNOWN"


def _tree_state(repo: Path) -> str:
    """HEAD, refs, local git config, the index, status, and every directory, link, file mode and file
    byte of the work tree."""
    h = hashlib.sha256()
    for root, dirs, files in os.walk(repo):
        here = Path(root)
        if here == repo:
            dirs[:] = [d for d in dirs if d != ".git"]
            files = [f for f in files if f != ".git"]
        dirs.sort()
        for name in sorted(files) + [d for d in dirs if (here / d).is_symlink()]:
            f = here / name
            h.update(f.relative_to(repo).as_posix().encode("utf-8", "surrogateescape") + b"\0")
            try:
                h.update(oct(f.lstat().st_mode).encode())
                h.update(os.readlink(f).encode() if f.is_symlink() else hashlib.sha256(f.read_bytes()).digest())
            except OSError as e:
                h.update(f"unreadable {e.errno}".encode())
        h.update(b"dir " + here.relative_to(repo).as_posix().encode("utf-8", "surrogateescape") + b"\0")
    return "\0".join([
        git("rev-parse", "HEAD", cwd=repo),
        git("for-each-ref", "--format=%(refname) %(objectname)", cwd=repo),
        git("config", "--local", "--list", cwd=repo, check=False),
        git("ls-files", "--stage", "-z", cwd=repo),
        git("status", "--porcelain=v1", "--untracked-files=all", "-z", cwd=repo),
        h.hexdigest(),
    ])


def run_review(base: str, head: str, author: str, dry_run: bool = False, trust_tree: bool = False,
               repo: Path = REPO) -> Path | None:
    """Review base..head (full SHAs); the reviewer reads the diff and the files, and runs no change code."""
    cfg, source = config(base, repo)
    if source == "tree" and not (trust_tree or dry_run):
        raise GateError(f"the base has no {CONFIG}; read the work-tree copy, then pass --trust-tree-config")
    reviewer = OTHER[author]
    vcfg = cfg["vendors"][reviewer]
    cmd = [a.replace("{model}", vcfg["model"]) for a in vcfg["command"]]
    diff = diff_bytes(base, head, repo)
    dsha = hashlib.sha256(diff).hexdigest()
    read = string.Template(vcfg.get("read", "")).substitute(base=base, head=head)
    prompt = string.Template(cfg["prompt"]).substitute(
        base=base, head=head, author=author, reviewer=reviewer, diff_sha256=dsha, read=read
    )
    if vcfg.get("diff_in_prompt"):
        prompt += "\n<diff>\n" + diff.decode("utf-8", "replace") + "\n</diff>\n"
    env = scrubbed_env(cfg.get("env_pass", []) + vcfg.get("env_pass", []))
    env.update(vcfg.get("env_set", {}))
    if dry_run:
        print(f"config from {source}; environment: {', '.join(sorted(env))}")
        print(" ".join(cmd) + "  < prompt")
        print(prompt if len(prompt) < 20000 else prompt[:20000] + "\n[... prompt truncated in the dry run]")
        return None
    exe = shutil.which(cmd[0], path=env.get("PATH") or env.get("Path"))
    if exe is None:
        raise GateError(f"{cmd[0]} (the {reviewer} CLI) is not on PATH")
    before = _tree_state(repo)
    proc = subprocess.run([exe, *cmd[1:]], cwd=repo, input=prompt.encode("utf-8"), capture_output=True,
                          env=env, timeout=int(cfg.get("timeout_s", 3600)))
    output = proc.stdout.decode("utf-8", "replace")
    if _tree_state(repo) != before:
        raise GateError("the reviewer changed the work tree; record not written")
    if proc.returncode != 0:
        raise GateError(f"{cmd[0]} exited {proc.returncode}: {proc.stderr.decode('utf-8', 'replace')[-2000:]}")
    directory = store(repo)
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{base[:12]}-{dsha[:12]}-{reviewer}"
    (directory / f"{stem}.txt").write_text(output, encoding="utf-8")
    record = {
        "format": FORMAT,
        "base_sha": base,
        "head_sha": head,
        "diff_sha256": dsha,
        "author_vendor": author,
        "reviewer_vendor": reviewer,
        "reviewer_cli": cmd[0],
        "reviewer_model": vcfg["model"],
        "config_from": source,
        "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": parse_verdict(output),
        "output": f"{stem}.txt",
        "dismissal": None,
    }
    path = directory / f"{stem}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return path


def attach_dismissal(directory: Path, base: str, diff_sha: str, author: str | None, reason: str,
                     mode: str = "bring-up") -> Path:
    """Write a dismissal onto the last CHANGES REQUIRED record it settles on its own, whatever the other
    records of the diff say; refuse when enforce() would honor it on none."""
    if not written_reason(reason):
        raise GateError("dismissal not written: the reason is empty")
    records = load_records(directory)
    targets = [r for r in records if author in VENDORS and r.get("base_sha") == base
               and r.get("diff_sha256") == diff_sha and r.get("format") == FORMAT
               and r.get("author_vendor") == author and r.get("reviewer_vendor") == OTHER[author]]
    if not targets:
        raise GateError("dismissal not written: " + "; ".join(enforce(records, base, diff_sha, author, mode)))
    eligible = [r for r in targets if r.get("verdict") == "CHANGES REQUIRED"]
    if not eligible:
        raise GateError(f"dismissal not written: {targets[-1]['_file']} records verdict {targets[-1].get('verdict')!r}; "
                        "only a CHANGES REQUIRED verdict can be dismissed")
    problems = {r["_file"]: enforce([dict(r, dismissal=reason)], base, diff_sha, author, mode) for r in eligible}
    target = next((r for r in reversed(eligible) if not problems[r["_file"]]), None)
    if target is None:
        raise GateError("dismissal not written: it would not settle "
                        + "; ".join(f"{f}: {'; '.join(p)}" for f, p in problems.items()))
    target["dismissal"] = reason
    path = directory / target.pop("_file")
    target.pop("_output", None)
    path.write_text(json.dumps(target, indent=2) + "\n", encoding="utf-8")
    return path


def dismiss(base: str, head: str, reason: str, author: str | None, mode: str = "bring-up", repo: Path = REPO) -> Path:
    """Attach a written dismissal of the remaining findings to the current diff's record."""
    return attach_dismissal(store(repo), base, diff_sha256(base, head, repo), author, reason, mode)
