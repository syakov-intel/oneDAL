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
"""Review record (E7): a fresh, cross-vendor, settled record exists for the diff; run by `x review --enforce`."""

import tomllib

from xlib import review
from xlib.core import GateError

# Records live outside the tree, so `x check` leaves this to `x review --enforce` on the trusted base.
TREE_CHECK = False


def run(ctx):
    if ctx.fixture:
        meta = tomllib.loads((ctx.case / "review-case.toml").read_text(encoding="utf-8"))
        author, err = review.effective_author(meta.get("trailer_vendor"), meta.get("author_override"))
        if err:
            return [err]
        mode = meta.get("mode", "bring-up")
        # review-case.toml `diffs` ("<a>..<b>" = sha256, b = "HEAD" for the head) stands for git diff.
        diffs = meta.get("diffs")
        diff_of = (lambda a, b: diffs.get(f"{a}..{b}")) if isinstance(diffs, dict) else None
        if "rerun" in meta:
            # The record `x review` writes after its reviewer ran again, under the same stem.
            rerun = meta["rerun"]
            review.save_record(ctx.case / "records", rerun["stem"], rerun["output"], rerun["record"])
        if "follow" in meta:
            # The round `x review --fixes-since` would follow: follow.round, from the diff follow.prior.
            f = meta["follow"]
            anchor, problem = review.round_to_follow(review.load_records(ctx.case / "records"), meta["base_sha"],
                                                     f["prior"], meta["diff_sha256"], author,
                                                     review.OTHER.get(author), diff_of, f["since"], mode)
            if problem or anchor["_file"] != f["round"]:
                return [problem or f"x review would follow {anchor['_file']}, not {f['round']}"]
        if "dismiss" in meta:
            # `x review --dismiss <reason>` on these records, then enforcement on what it wrote.
            before = {p.name: p.read_bytes() for p in (ctx.case / "records").glob("*")}
            try:
                path = review.attach_dismissal(ctx.case / "records", meta["base_sha"], meta["diff_sha256"], author,
                                               meta["dismiss"], mode, diff_of)
                if meta.get("dismissed", path.name) != path.name:
                    return [f"the dismissal went to {path.name}, not {meta['dismissed']}"]
            except GateError as e:
                # A refusal that still wrote a record must not show the message the fail case expects.
                after = {p.name: p.read_bytes() for p in (ctx.case / "records").glob("*")}
                return [str(e)] if after == before else ["a refused dismissal changed the records"]
        records = review.load_records(ctx.case / "records")
        return review.enforce(records, meta["base_sha"], meta["diff_sha256"], author, mode, diff_of)
    base = review.resolve(ctx.base_ref(), ctx.repo)
    head = review.resolve(ctx.opts.get("head", "HEAD"), ctx.repo)
    author, err = review.effective_author(review.author_vendor(base, head, ctx.repo), ctx.opts.get("author"))
    if err:
        return [err]
    dsha = review.diff_sha256(base, head, ctx.repo)
    mode = ctx.budgets().get("mode", "bring-up")
    return review.enforce(review.load_records(review.store(ctx.repo)), base, dsha, author, mode,
                          review.diff_checker(head, ctx.repo))
