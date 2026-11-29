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
"""Command line of dev/gates/x."""

from __future__ import annotations

import argparse
import os
import platform
import sys
import tempfile
from pathlib import Path

from . import results, review, spec, t0, zone
from .core import REPO, TRACERS, Ctx, GateError, discover, run_fixtures, sha256_text

def _check(args) -> int:
    checks = discover()
    if args.list:
        for c in checks:
            where = "" if c.tree else f"({c.runs_in or 'not in x check'}) "
            print(f"{c.name:16} {where}{c.doc}")
        return 0
    unknown = set(args.names) - {c.name for c in checks}
    if unknown:
        raise GateError(f"unknown check(s): {', '.join(sorted(unknown))} (x check --list)")
    if args.fixtures:
        bad = run_fixtures(checks, set(args.names) or None)
        print(f"fixtures: {bad} failed" if bad else "fixtures: all passed")
        return 1 if bad else 0
    if args.results and (len(args.names) != 1 or not next(c for c in checks if c.name == args.names[0]).tree):
        raise GateError("--results records one check of x check: name exactly one "
                        "(x check gate_g --results dev/gates/results/G.json)")
    ctx = Ctx(root=REPO, base=args.base)
    record = next((c for c in checks if c.name == args.names[0]), None) if args.results else None
    frozen = tempfile.TemporaryDirectory(prefix="x-check-inputs-") if record else None
    if record:
        # The recorded check reads a copy of its inputs taken once, so it uses exactly what is fingerprinted.
        inputs = tuple(dict.fromkeys(((record.requires,) if record.requires else ()) + record.inputs))
        snapshot = _freeze(ctx, inputs, Path(frozen.name))
        if record.requires and snapshot.get(record.requires) is None:
            frozen.cleanup()
            raise GateError(f"{record.name} decides nothing without {record.requires}; nothing recorded")
        ctx = Ctx(root=Path(frozen.name), base=ctx.base_ref())
    try:
        mode = zone.mode(ctx)
    except Exception as e:  # noqa: BLE001
        mode = f"unreadable ({type(e).__name__})"
    print(f"x check (base {ctx.base_ref()[:12]}, mode {mode})")
    failed, msgs = 0, []
    for c in checks:
        if args.names and c.name not in args.names:
            continue
        if not c.tree:
            print(f"--   {c.name}: runs in {c.runs_in or 'its own command'}, not in x check")
            continue
        try:
            msgs = c.run(ctx)
        except Exception as e:  # noqa: BLE001
            msgs = [f"error: {type(e).__name__}: {e}"]
        print(f"{'ok  ' if not msgs else 'FAIL'} {c.name}")
        for m in msgs:
            print(f"       {m}")
        failed += bool(msgs)
    print(f"{failed} check(s) failed" if failed else "all checks passed")
    if record:
        frozen.cleanup()
        path = Path(args.results)
        rec = results.record(path.stem, f"check {record.name}", 1 if failed else 0,
                             {"python": platform.python_version()},
                             {"messages": msgs, "base": ctx.base_ref(), "inputs_sha256": snapshot},
                             path.resolve())
        print(f"results: {rec}")
    return 1 if failed else 0


def _freeze(ctx: Ctx, files: tuple, dest: Path) -> dict:
    """Copy each input file of a check that exists and reads as text into dest; sha256 of each copy
    (LF-normalized), None for one that is missing or unreadable."""
    out = {}
    for f in files:
        try:
            text = ctx.text(f) if ctx.exists(f) else None
        except (OSError, UnicodeDecodeError):
            text = None
        if text is not None:
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            (dest / f).write_text(text, encoding="utf-8", newline="\n")
        out[f] = sha256_text(text) if text is not None else None
    return out


def _expand(ctx: Ctx, paths: list[str]) -> list[str]:
    out = []
    root = os.path.abspath(ctx.root)
    for p in paths:
        # abspath and relpath keep the case as typed: matching is case-sensitive even on Windows.
        if os.path.isabs(p) or os.path.exists(p):
            p = os.path.relpath(os.path.abspath(p), root)
            if p == os.pardir or p.startswith(os.pardir + os.sep):
                raise GateError(f"{p} is outside the repository")
        p = p.replace("\\", "/").strip("/") if p not in ("/", ".") else ""
        if p == "" or ctx.path(p).is_dir():
            out += [f for f in ctx.files() if not p or f.startswith(p + "/")]
        else:
            out.append(p)
    return out


def _zone(args) -> int:
    ctx = Ctx(root=REPO, base=args.base)
    if args.github:
        errors, pushed = zone.github_errors(args.github)
        blocking, inherited = zone.split_github_errors(errors, pushed, ctx.base_text(zone.CODEOWNERS))
        for e in blocking:
            print(f"line {e.get('line')}: {e.get('kind')}: {(e.get('message') or '').splitlines()[0]}")
        print(f"GitHub CODEOWNERS errors for {args.github}: {len(blocking)} blocking, "
              f"{len(inherited)} inherited (upstream owners without write access)")
        return 1 if blocking else 0
    if args.report:
        items = zone.red_changes(ctx)
        print(zone.render_report(ctx, items))
        return 1 if any(c.problem for c in items) else 0
    paths = [p for _, p in ctx.changes()] if args.changed else _expand(ctx, args.paths)
    if not paths:
        raise GateError("give paths, --changed, --report or --github")
    owner = zone.classify(zone.parse(ctx.text(zone.CODEOWNERS)), paths)
    colors = []
    for p in paths:
        c = zone.color_of(owner[p])
        colors.append(c)
        where = owner[p].where if owner[p] else "no rule (unowned = yellow)"
        print(f"{c or 'unknown':7} {p}  {where}")
    lvl = zone.level(colors)
    md = zone.mode(ctx)
    print(f"level: {lvl} (mode {md}: {'reported, not blocked' if md == 'bring-up' else 'red needs a named human'})")
    return 1 if md == "enforced" and lvl == "red" else 0


def _review(args) -> int:
    base = review.resolve(args.base or Ctx(root=REPO).pin_sha())
    head = review.resolve(args.head)
    if not base or not head:
        raise GateError(f"cannot resolve {args.base or 'the pin'} or {args.head} to a commit")
    if args.fixes_since and args.enforce:
        raise GateError("--fixes-since starts a verification round; --enforce takes no round")
    if args.enforce:
        ctx = Ctx(root=REPO, base=base, opts={"author": args.author, "head": head})
        msgs = [c for c in discover() if c.name == "review_record"][0].run(ctx)
        for m in msgs:
            print(f"FAIL {m}")
        print("review record: ok" if not msgs else "review record: rejected")
        return 1 if msgs else 0
    author, err = review.effective_author(review.author_vendor(base, head), args.author)
    if err:
        raise GateError(err)
    if author not in review.VENDORS:
        raise GateError("no Co-Authored-By trailer names a vendor; pass --author anthropic|openai")
    since = review.resolve(args.fixes_since) if args.fixes_since else None
    path = review.run_review(base, head, author, dry_run=args.dry_run, trust_tree=args.trust_tree_config, since=since)
    if path:
        rec = path.read_text(encoding="utf-8")
        print(f"record: {path}\n{rec}")
    return 0


def _verify(args) -> int:
    ctx = Ctx(root=REPO)
    rel = f"dev/formal/{args.algo}/spec.md"
    if not ctx.exists(rel):
        have = ", ".join(sorted(r.split("/")[2] for r in spec.specs(ctx))) or "none"
        raise GateError(f"no {rel}; specs: {have}")
    errors = spec.validate(ctx, rel)
    for e in errors:
        print(f"FAIL {e}")
    tiers = ("fast", "slow") if args.slow else ("fast",)
    outcomes = spec.verify(ctx, rel, tiers, args.dry_run) if not errors else []
    for o in outcomes:
        if o.state == "pending" and args.due and TRACERS.index(o.prop.pending.group(1)) > TRACERS.index(args.due):
            o.state = "not due"
        print(f"{o.state:11} P{o.prop.num}. {o.prop.title}  {o.detail}")
    states = ("passed", "failed", "unavailable", "pending", "not due", "skipped", "listed")
    counts = {s: sum(o.state == s for o in outcomes) for s in states}
    print("verify " + args.algo + ": " + ", ".join(f"{n} {s}" for s, n in counts.items() if n))
    ok = not errors and not args.dry_run and counts["failed"] == counts["unavailable"] == counts["pending"] == 0
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="x", description="One entry point: python dev/gates/x <verb>.")
    sub = ap.add_subparsers(dest="verb", required=True)
    p = sub.add_parser("build", help="clean Make and Bazel release builds at the pin, compared with the T0 baseline (T0)")
    p.add_argument("--repeat", type=int, default=1, help="clean builds in a row; each later one is compared with the first")
    p.add_argument("--record-baseline", action="store_true",
                   help="write dev/gates/baselines/T0* from the last build (results gate `baseline`, not `build`)")
    p = sub.add_parser("test", help="covariance and PCA Bazel CPU tests, smoke test of the Make packages (T0)")
    p = sub.add_parser("bench", help="per-cell paired benchmark of dense covariance; A/A unless --b differs (T0)")
    p.add_argument("--a", help="release tree A (default: __release_lnx)")
    p.add_argument("--b", help="release tree B (default: A, an A/A run)")
    p.add_argument("--stage", default="S2", choices=("S2", "S3", "S4"), help="stage whose perf margin an A/B run uses")
    p.add_argument("--cells", metavar="GLOB", help="only these cells (shape.dtype.isa.tN.options); not the gate")
    for verb in ("build", "test", "bench"):
        sp = sub.choices[verb]
        sp.add_argument("--results", help="results file (default: dev/gates/results/T0.json)")
        sp.add_argument("--logs", help="log directory (default: __work_t0/logs)")
    p = sub.add_parser("verify", help="check an algorithm spec and run its fast-tier evidence")
    p.add_argument("algo")
    p.add_argument("--slow", action="store_true", help="also run the slow tier (Lean, TLA+)")
    p.add_argument("--dry-run", action="store_true", help="list the commands without running them")
    p.add_argument("--due", choices=TRACERS, help="allow properties pending on a later tracer")
    p = sub.add_parser("check", help="run the checks (or their fixtures)")
    p.add_argument("names", nargs="*")
    p.add_argument("--fixtures", action="store_true", help="run every check on its pass and fail fixtures")
    p.add_argument("--list", action="store_true")
    p.add_argument("--base", help="base commit for diffs (default: the pin)")
    p.add_argument("--results", metavar="FILE", help="record the one named check's outcome and messages in FILE "
                   "(gate G: dev/gates/results/G.json)")
    p = sub.add_parser("zone", help="color zone of paths; red-zone change report")
    p.add_argument("paths", nargs="*")
    p.add_argument("--changed", action="store_true", help="zone of every file changed since the base")
    p.add_argument("--report", action="store_true", help="red-zone change report: old value, new value, reason")
    p.add_argument("--base", help="base commit (default: the pin)")
    p.add_argument("--github", metavar="OWNER/REPO[@REF]", help="CODEOWNERS errors reported by GitHub")
    p = sub.add_parser("review", help="cross-vendor review of base..head; --enforce checks the record")
    p.add_argument("--base", help="base commit (default: the pin)")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--author", choices=review.VENDORS, help="vendor that wrote the diff (default: commit trailers)")
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true", help="print the reviewer command and prompt")
    modes.add_argument("--enforce", action="store_true",
                       help="reject a missing, stale, same-vendor, unanchored or unsettled record; only AGREE settles (ADR 0011)")
    p.add_argument("--trust-tree-config", action="store_true",
                   help="use the work-tree review.toml when the base has none (bootstrap; config_from = tree)")
    p.add_argument("--fixes-since", metavar="COMMIT",
                   help="verification round: review only COMMIT..head, the fixes and rebuttals after the recorded round "
                   "(full or verification) whose head is COMMIT; the record covers base..head (dev/gates/README.md)")
    args = ap.parse_args(argv)
    try:
        if args.verb == "build" and args.repeat < 1:
            raise GateError("--repeat must be at least 1")
        return {"check": _check, "zone": _zone, "review": _review, "verify": _verify, "build": t0.build,
                "test": t0.test, "bench": t0.bench_cmd}[args.verb](args)
    except GateError as e:
        print(f"x {args.verb}: {e}", file=sys.stderr)
        return 1
