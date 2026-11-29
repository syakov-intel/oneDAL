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
import functools
import hashlib
import itertools
import json
import os
import re
import shutil
import string
import subprocess
import tomllib
from pathlib import Path

from . import zone
from .core import REPO, Ctx, GateError, git, git_ok, normalize, run

CONFIG = "dev/gates/review.toml"
FORMAT = 1
# A verification round's record; an enforcer that knows only FORMAT rejects it instead of reading it as a full review.
VERIFY_FORMAT = 2
VENDORS = ("anthropic", "openai")
OTHER = {"anthropic": "openai", "openai": "anthropic"}
_VENDOR_WORDS = {"anthropic": re.compile(r"claude|anthropic", re.I), "openai": re.compile(r"codex|openai|\bgpt", re.I)}
_TRAILER = re.compile(r"^co-authored-by:\s*(.+)$", re.I | re.M)
_RECORD_STRINGS = ("base_sha", "diff_sha256", "author_vendor", "reviewer_vendor", "verdict", "output")
_VERDICT = re.compile(r"^VERDICT: (AGREE|CHANGES REQUIRED)\s*$")
_SCOPE_KEYS = ("since", "diff_sha256", "prior_diff_sha256", "prior_output_sha256", "prior")
# Only an AGREE verdict settles a review (ADR 0011); a finding is fixed or rebutted, never dismissed.
AGREE_ONLY = "only AGREE settles a review: fix or rebut each finding, then run x review --fixes-since"
# Appended to the prompt of a verification round, whose change is the fix-only diff since..head.
VERIFY_NOTE = """
Verification round: the change above holds only the fixes made after the review round (full, or
an earlier verification round) of `git diff $base $since`. That round's output, its recorded
dismissal (a note from before ADR 0011, if any; it settles nothing), the outputs of the other rounds
of that diff with findings (this round settles them too) and the messages of the fix commits (which
say how each finding was fixed or rebutted) follow between tags. Check that each finding is fixed,
or rebutted with a reason you accept (say so; report again a finding you still hold), and that the
fixes add no new problem.
<findings>
$findings
</findings>
<other_rounds>
$others
</other_rounds>
<dismissal>
$dismissal
</dismissal>
<commits>
$commits
</commits>
"""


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


def is_full(rec: dict) -> bool:
    return rec.get("format") == FORMAT and rec.get("scope") is None


def is_verification(rec: dict) -> bool:
    return rec.get("format") == VERIFY_FORMAT and isinstance(rec.get("scope"), dict)


def output_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def has_verdict(rec: dict) -> bool:
    """The record gives AGREE or CHANGES REQUIRED, and its reviewer output ends with that verdict."""
    return (rec.get("verdict") in ("AGREE", "CHANGES REQUIRED") and rec.get("_output") is not None
            and parse_verdict(rec["_output"]) == rec.get("verdict"))


def open_findings(rec: dict) -> bool:
    """A CHANGES REQUIRED round has open findings until a later round accepts their fix or rebuttal;
    a dismissal in the record does not close them (ADR 0011)."""
    return rec.get("verdict") == "CHANGES REQUIRED"


def shown_others(rec: dict, records: list[dict]) -> set[str]:
    """The other rounds of its prior's diff a verification round was shown (scope.shown: file -> output
    sha256) that are still recorded with that output."""
    shown = rec["scope"].get("shown") if is_verification(rec) else None
    if not isinstance(shown, dict):
        return set()
    outputs = {r["_file"]: r["_output"] for r in records if r.get("_output") is not None}
    return {f for f, sha in shown.items() if f in outputs and sha == output_sha256(outputs[f])}


def basis(rec: dict) -> tuple[str, str | None]:
    """What a verification round of the fixes after this round is shown: its output and dismissal (a
    field x review writes as null since ADR 0011; editing it later breaks the chain)."""
    return output_sha256(rec["_output"]), rec.get("dismissal")


def _round_of(r: dict, base: str, diff_sha: str, author: str | None, reviewer: str | None, mode: str) -> bool:
    """A full or verification record of base and diff_sha by these vendors with a verdict; in enforced
    mode, one from the base config."""
    return ((is_full(r) or is_verification(r)) and r.get("base_sha") == base and r.get("diff_sha256") == diff_sha
            and r.get("author_vendor") == author and r.get("reviewer_vendor") == reviewer and has_verdict(r)
            and (mode != "enforced" or r.get("config_from") == "base"))


def chain(rec: dict, records: list[dict], diff_of=None, mode: str = "bring-up", head: str = "HEAD",
          seen: tuple[str, ...] = (), ancestor=None) -> tuple[list[dict], str | None]:
    """(the rounds rec follows, back to a full review; None) when rec, with this head, stands: a full
    review, or a verification round whose diffs are unchanged, whose head (so the fix commit messages
    it was shown) is in the history of head, whose other rounds shown (scope.shown) are recorded with the
    output it was shown, and whose round before (scope.prior) is recorded with the output and dismissal
    it was shown and stands in turn; otherwise ([], why). diff_of(a, b), when given,
    recomputes the diff sha256 of commits a..b, and ancestor(a, b) says whether a is b or an ancestor
    of b ("HEAD": the enforced head)."""
    if is_full(rec):
        return [], None
    scope = rec["scope"]
    if not all(isinstance(scope.get(k), str) for k in _SCOPE_KEYS):
        return [], f"its scope needs {', '.join(_SCOPE_KEYS)}"
    if ancestor is not None and not (isinstance(rec.get("head_sha"), str) and ancestor(rec["head_sha"], head)):
        return [], (f"its head {str(rec.get('head_sha'))[:12]} is not in the history of "
                    f"{head if head == 'HEAD' else head[:12]}, nor are the commit messages it was shown")
    if diff_of is not None and diff_of(rec["base_sha"], scope["since"]) != scope["prior_diff_sha256"]:
        return [], f"git diff {rec['base_sha'][:12]} {scope['since'][:12]} is not the diff of the round it follows"
    if diff_of is not None and diff_of(scope["since"], head) != scope["diff_sha256"]:
        return [], f"git diff {scope['since'][:12]} {head if head == 'HEAD' else head[:12]} is not the fix diff it reviewed"
    if scope.get("prior_dismissal") is not None and not isinstance(scope.get("prior_dismissal"), str):
        return [], "its scope.prior_dismissal is not a string or null"
    shown = scope.get("shown", {})
    if not isinstance(shown, dict):
        return [], "its scope.shown is not a table of record files and output sha256"
    outputs = {r["_file"]: r.get("_output") for r in records}
    gone = sorted(f for f, sha in shown.items() if outputs.get(f) is None or output_sha256(outputs[f]) != sha)
    if gone:
        return [], f"{gone[0]}, which it was shown, is not recorded with that output"
    base, prior_sha, seen = rec["base_sha"], scope["prior_diff_sha256"], seen + (rec["_file"],)
    author, reviewer = rec.get("author_vendor"), rec.get("reviewer_vendor")
    prior = next((r for r in records if r["_file"] == scope["prior"] and r["_file"] not in seen), None)
    if prior is None or not _round_of(prior, base, prior_sha, author, reviewer, mode) or basis(prior) != (
            scope["prior_output_sha256"], scope.get("prior_dismissal")):
        quals = " with the findings and dismissal the round was given" + (
            ", from the base config (enforced mode)" if mode == "enforced" else "")
        return [], f"no review by {reviewer} of diff {prior_sha[:12]} on base {base[:12]} is recorded{quals}"
    links, why = chain(prior, records, diff_of, mode, scope["since"], seen, ancestor)
    if why:
        return [], f"{prior['_file']}, the round it follows, does not stand: {why}"
    links = [prior] + links
    why = _link_problem(records, base, prior_sha, rec["diff_sha256"], author, reviewer, mode, links, seen,
                        shown_others(rec, records))
    return ([], why) if why else (links, None)


def _link_problem(records: list[dict], base: str, prior_sha: str, final_sha: str, author: str | None,
                  reviewer: str | None, mode: str, links: list[dict], seen: tuple[str, ...],
                  shown: set[str] = frozenset()) -> str | None:
    """Why a verification round of the fixes after links[0], a round of diff prior_sha, cannot stand for
    final_sha: another review of that diff has open findings that neither this chain nor the round
    (shown) was shown, or a round of that diff was verified for another diff outside this chain."""
    mine = {r["_file"] for r in links} | set(seen) | set(shown)
    hidden = [r for r in records if r["_file"] not in mine and _round_of(r, base, prior_sha, author, reviewer, mode)
              and open_findings(r)]
    if hidden:
        return f"{hidden[0]['_file']} also reviewed diff {prior_sha[:12]}, and its findings were not shown to the round"
    # A verification of the same diff (a rebuttal) stays at that diff; its findings count as hidden above.
    # Like those, a fork counts only as a round that can count: a verdict, trusted config.
    other = sorted({str(r.get("diff_sha256")) for r in records if is_verification(r) and r["_file"] not in seen
                    and _round_of(r, base, r.get("diff_sha256"), author, reviewer, mode)
                    and r["scope"].get("prior_diff_sha256") == prior_sha
                    and r.get("diff_sha256") not in (final_sha, prior_sha)})
    if other:
        return (f"the review of diff {prior_sha[:12]} was already verified for diff {other[0][:12]}; "
                "verify the fixes after that round instead, or run a full round")
    return None


def passed_on(chains: dict[str, tuple[list[dict], str | None]], records: list[dict]) -> set[str]:
    """Records whose output a standing round was shown, as a round it follows or as another round of a
    followed diff (scope.shown): their findings are that round's to settle. Only chains of trusted rounds
    with a verdict may be given (_round_of)."""
    by = {r["_file"]: r for r in records}
    out = set()
    for head, (links, why) in chains.items():
        if not why:
            out |= {r["_file"] for r in links}
            out |= {f for r in [by[head]] + links for f in shown_others(r, records)}
    return out


def round_to_follow(records: list[dict], base: str, prior_sha: str, final_sha: str, author: str | None,
                    reviewer: str | None, diff_of=None, since: str = "HEAD", mode: str = "bring-up",
                    ancestor=None) -> tuple[dict | None, list[str], str | None]:
    """(round, others, problem): the round of diff prior_sha with head since that a new verification
    round of the fixes up to final_sha follows (of those that stand, one with findings no other round
    was shown, else the latest), and the other rounds of that diff with findings, shown to it as well."""
    cands = [r for r in records if _round_of(r, base, prior_sha, author, reviewer, mode)]
    chains = {r["_file"]: chain(r, records, diff_of, mode, since, (), ancestor) for r in cands}
    standing = [r for r in cands if not chains[r["_file"]][1]]
    if not standing:
        why = chains[cands[-1]["_file"]][1] if cands else None
        return None, [], (f"{cands[-1]['_file']} does not stand: {why}" if cands
                          else f"no review by {reviewer} of diff {prior_sha[:12]} on base {base[:12]} is recorded")
    shown = passed_on(chains, records)
    anchor = max(standing, key=lambda r: (open_findings(r) and r["_file"] not in shown, str(r.get("created_utc", ""))))
    links = [anchor] + chains[anchor["_file"]][0]
    mine = {r["_file"] for r in links}
    others = sorted(r["_file"] for r in cands if r["_file"] not in mine and open_findings(r))
    return anchor, others, _link_problem(records, base, prior_sha, final_sha, author, reviewer, mode, links, (),
                                         set(others))


def enforce(records: list[dict], base: str, diff_sha: str, author: str | None, mode: str = "bring-up",
            diff_of=None, ancestor=None) -> list[str]:
    """Reject a missing, stale, same-vendor or unsettled record: only an AGREE of the diff at the end of
    a standing chain settles it (ADR 0011); enforced mode also needs base config."""
    if author not in VENDORS:
        return [f"author vendor is {author or 'unknown'}: name it with --author ({' or '.join(VENDORS)})"]
    for_base = [r for r in records if r.get("base_sha") == base]
    current = [r for r in for_base if r.get("diff_sha256") == diff_sha]
    if not current:
        if for_base:
            old = ", ".join(sorted({str(r.get("diff_sha256", "?"))[:12] for r in for_base}))
            return [f"stale: records for base {base[:12]} cover diff {old}, not the current diff {diff_sha[:12]}"]
        return [f"missing: no review record for base {base[:12]} and diff {diff_sha[:12]}"]
    valid = [r for r in current if is_full(r) or is_verification(r)]
    if not valid:
        return [f"unreadable: {', '.join(r['_file'] for r in current)} not in record format {FORMAT}, "
                f"or {VERIFY_FORMAT} with a scope"]
    mine = [r for r in valid if r.get("author_vendor") == author]
    if not mine:
        claimed = ", ".join(sorted({str(r.get("author_vendor")) for r in valid}))
        return [f"author mismatch: records name author {claimed}, the commits name {author}"]
    other = [r for r in mine if r.get("reviewer_vendor") in OTHER and r.get("reviewer_vendor") != author]
    if not other:
        return [f"same-vendor: author is {author}; no record from {OTHER[author]} for this diff"]
    # A verification round counts only at the end of an unbroken chain of rounds back to a full review.
    chains = {r["_file"]: chain(r, records, diff_of, mode, "HEAD", (), ancestor) for r in other}
    why = {f: c[1] for f, c in chains.items()}
    if all(why.values()):
        return [f"unanchored: {other[-1]['_file']} is a verification round, but {why[other[-1]['_file']]}"]
    every, other = other, [r for r in other if not why[r["_file"]]]
    # A record counts only with its reviewer output, whose last line gives the recorded verdict.
    consistent = [r for r in other if r.get("_output") is not None and parse_verdict(r["_output"]) == r.get("verdict")]
    settled = [r for r in consistent if r.get("verdict") == "AGREE"]
    if not settled and len(consistent) < len(other):
        r = [r for r in other if r not in consistent][-1]
        got = "is missing" if r.get("_output") is None else f"ends with verdict {parse_verdict(r['_output'])}"
        return [f"unsettled: {r['_file']} records verdict {r.get('verdict')!r}, but its output {r.get('output')!r} {got}"]
    if not settled and other[-1].get("verdict") != "CHANGES REQUIRED":
        return [f"unsettled: {OTHER[author]} gave no verdict ({other[-1].get('verdict')!r}); run the review again"]
    if not settled:
        return [f"unsettled: {OTHER[author]} verdict is {other[-1].get('verdict')!r}; {AGREE_ONLY}"]
    # No record of the diff, standing or not, hides another's findings unless a standing round of this
    # diff was shown them (a rebuttal); enforced mode trusts only the base config.
    rounds = [r for r in every if _round_of(r, base, diff_sha, author, OTHER[author], mode)]
    shown = passed_on({r["_file"]: chains[r["_file"]] for r in rounds}, records)
    left = [r for r in rounds if open_findings(r) and r["_file"] not in shown]
    if left:
        return [f"unsettled: {OTHER[author]} verdict is 'CHANGES REQUIRED' "
                f"({left[-1]['_file']}; another record of the diff does not settle it)"]
    if mode == "enforced" and not any(r.get("config_from") == "base" for r in settled):
        return ["untrusted: in enforced mode the reviewer config must come from the base commit (config_from = base)"]
    return []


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


def verification_scope(base: str, since: str, head: str, author: str, repo: Path = REPO,
                       records: list[dict] | None = None, final: str | None = None) -> tuple[dict, str]:
    """(scope, prompt note) of a verification round of the fixes since..head: the round of
    git diff base since it follows (round_to_follow, under the mode in budgets.toml), with that round's
    output and dismissal, the outputs of the other rounds of that diff with findings (scope.shown) and
    the fix commit messages; records default to the record store, final (the diff sha256 of base..head)
    to a fresh git diff."""
    if since == head or not (git_ok("merge-base", "--is-ancestor", base, since, cwd=repo)
                             and git_ok("merge-base", "--is-ancestor", since, head, cwd=repo)):
        raise GateError(f"--fixes-since needs a commit after the base and before the head, not {since[:12]}")
    prior = diff_sha256(base, since, repo)
    records = load_records(store(repo)) if records is None else records
    final = diff_sha256(base, head, repo) if final is None else final
    anchor, others, problem = round_to_follow(records, base, prior, final, author, OTHER[author],
                                              diff_of=diff_checker(head, repo), since=since,
                                              mode=zone.mode(Ctx(root=repo, base=base)),
                                              ancestor=ancestry_checker(head, repo))
    if problem:
        raise GateError(f"no verification round: {problem}")
    outputs = {r["_file"]: r["_output"] for r in records if r["_file"] in others}
    commits = git("log", "--format=%H%n%B", f"{since}..{head}", cwd=repo).strip()
    note = string.Template(VERIFY_NOTE).substitute(
        base=base, since=since, findings=anchor["_output"].strip(),
        others="\n\n".join(f"{f}:\n{outputs[f].strip()}" for f in others) or "(none)",
        dismissal=anchor.get("dismissal") or "(none)", commits=commits)
    return {"since": since, "prior_diff_sha256": prior, "prior_output_sha256": output_sha256(anchor["_output"]),
            "prior_dismissal": anchor.get("dismissal"), "prior": anchor["_file"],
            "shown": {f: output_sha256(outputs[f]) for f in others}}, note


def run_review(base: str, head: str, author: str, dry_run: bool = False, trust_tree: bool = False,
               repo: Path = REPO, since: str | None = None) -> Path | None:
    """Review base..head (full SHAs); the reviewer reads the diff and the files, and runs no change code.
    With since (the head of a recorded round, full or verification), review only the fixes since..head;
    the record still covers base..head and names the round it follows."""
    cfg, source = config(base, repo)
    if source == "tree" and not (trust_tree or dry_run):
        raise GateError(f"the base has no {CONFIG}; read the work-tree copy, then pass --trust-tree-config")
    reviewer = OTHER[author]
    vcfg = cfg["vendors"][reviewer]
    cmd = [a.replace("{model}", vcfg["model"]) for a in vcfg["command"]]
    final = diff_sha256(base, head, repo)
    shown, note, scope = base, "", None
    if since:
        scope, note = verification_scope(base, since, head, author, repo, final=final)
        shown = since
    diff = diff_bytes(shown, head, repo)
    dsha = hashlib.sha256(diff).hexdigest()
    read = string.Template(vcfg.get("read", "")).substitute(base=shown, head=head)
    prompt = string.Template(cfg["prompt"]).substitute(
        base=shown, head=head, author=author, reviewer=reviewer, diff_sha256=dsha, read=read
    ) + note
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
    stem = f"{base[:12]}-{final[:12]}-{reviewer}" + (f"-fix-{scope['prior_diff_sha256'][:12]}" if scope else "")
    record = {
        "format": VERIFY_FORMAT if scope else FORMAT,
        "base_sha": base,
        "head_sha": head,
        "diff_sha256": final,
        "author_vendor": author,
        "reviewer_vendor": reviewer,
        "reviewer_cli": cmd[0],
        "reviewer_model": vcfg["model"],
        "config_from": source,
        "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": parse_verdict(output),
        # Kept so records keep their format; x review never fills it, and a dismissal settles nothing (ADR 0011).
        "dismissal": None,
    }
    if scope:
        record["scope"] = dict(scope, diff_sha256=dsha)
    return save_record(store(repo), stem, output, record)


def save_record(directory: Path, stem: str, output: str, record: dict) -> Path:
    """Write the reviewer output and its record as <name>.txt and <name>.json, name the first of stem,
    stem-2, ... that is free: a rerun never overwrites an earlier round, so its findings still count."""
    directory.mkdir(parents=True, exist_ok=True)
    for n in itertools.count(1):
        name = stem if n == 1 else f"{stem}-{n}"
        if (directory / f"{name}.txt").exists():
            continue
        try:
            with open(directory / f"{name}.json", "x", encoding="utf-8") as f:
                (directory / f"{name}.txt").write_text(output, encoding="utf-8")
                f.write(json.dumps(dict(record, output=f"{name}.txt"), indent=2) + "\n")
        except FileExistsError:
            continue
        return directory / f"{name}.json"


def ancestry_checker(head: str, repo: Path = REPO):
    """ancestor(a, b) for chain(): commit a is b or an ancestor of b in the repository, "HEAD" being head."""
    @functools.cache
    def ancestor(a: str, b: str) -> bool:
        return git_ok("merge-base", "--is-ancestor", a, head if b == "HEAD" else b, cwd=repo)
    return ancestor


def diff_checker(head: str, repo: Path = REPO):
    """diff_of(a, b) for enforce(): the diff sha256 of a..b in the repository, "HEAD" being head; each
    pair runs git once, however many chains ask for it."""
    @functools.cache
    def diff_of(a: str, b: str) -> str | None:
        try:
            return diff_sha256(a, head if b == "HEAD" else b, repo)
        except GateError:
            return None
    return diff_of

