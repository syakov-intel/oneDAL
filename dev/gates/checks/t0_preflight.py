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
"""T0 preflight (T0): the host has every tool and library T0 needs; run by `python dev/gates/tools/t0_preflight.py`."""

import io
import subprocess
import tomllib

from xlib import preflight

# The host, not the tree, is checked; a fixture case replays a host recorded in host.toml.
TREE_CHECK = False
RUNS_IN = "python dev/gates/tools/t0_preflight.py, on the T0 host"


def _recorded(case):
    """host.toml, with patch.toml on top: its tools, env and files entries replace or add, its other keys
    replace, and `drop` lists "tools.<exe>", "env.<name>", "files.<path>" or top-level keys to remove.
    `want_versions` (name = version) is what the results toolchain must record."""
    host = tomllib.loads((case / "host.toml").read_text(encoding="utf-8"))
    patch = tomllib.loads((case / "patch.toml").read_text(encoding="utf-8")) if (case / "patch.toml").exists() else {}
    for key in patch.pop("drop", []):
        table, _, name = key.partition(".")
        (host.get(table, {}) if name else host).pop(name or table, None)
    for key, value in patch.items():
        host[key] = {**host.get(key, {}), **value} if key in ("tools", "env", "files") else value
    return host


def _collected(ctx) -> list[str]:
    """probe.toml: what probe() records of `environ`, and which __deps roots of the case tree (relative)
    it records as having an entry, must be `want_env` and `want_dirs`; every lookup of a tool (sysctl
    on macOS included) finds nothing, so none runs."""
    meta = tomllib.loads((ctx.case / "probe.toml").read_text(encoding="utf-8"))
    started, popen = [], subprocess.Popen

    def refuse(args, *a, **k):
        started.append(args)
        raise OSError("no process may start in this fixture")
    subprocess.Popen = refuse
    try:
        host = preflight.probe(environ=meta.get("environ", {}), repo=ctx.root, which=lambda exe: None)
    finally:
        subprocess.Popen = popen
    if started:
        return [f"probe() started {started}"]
    env, root = host["env"], ctx.root.as_posix()
    dirs = sorted(d[len(root) + 1:] for d in host["dirs"])
    return ([] if env == meta.get("want_env", {}) else [f"the probe keeps env {env}, not {meta.get('want_env', {})}"]) + (
        [] if dirs == sorted(meta.get("want_dirs", [])) else [f"the probe takes __deps roots {dirs}, not {meta.get('want_dirs', [])}"])


def run(ctx):
    if ctx.fixture and (ctx.case / "probe.toml").exists():
        return _collected(ctx)
    host = _recorded(ctx.case) if ctx.fixture else preflight.probe()
    out = io.StringIO()
    code, rows = preflight.report(host, out)
    missing = [line for line in out.getvalue().splitlines() if line.startswith("missing: ")]
    if code != (1 if missing else 0):
        missing.append(f"exit code {code} with {len(missing)} missing T0 requirement(s)")
    # The results entry keeps every version a met row found, each under its own key.
    entry = preflight.results_entry(host, rows, code)
    lost = [f"{r.name} {r.version}" for r in rows if r.ok and r.name and r.version not in ("-", "?", "")
            and entry["toolchain"].get(r.name) != r.version]
    if lost or entry["exit_code"] != code:
        missing.append(f"the results entry loses {', '.join(lost) or f'exit code {code}'}")
    for name, version in host.get("want_versions", {}).items():
        if entry["toolchain"].get(name) != version:
            missing.append(f"the results entry records {name} {entry['toolchain'].get(name)}, not {version}")
    return missing
