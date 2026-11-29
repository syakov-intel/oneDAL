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
"""T0 preflight (T0): the host has the tools and libraries T0 requires, Bazel's compiler aside (x build and x test check it); run by `python dev/gates/tools/t0_preflight.py`."""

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
    """probe.toml: what probe() records of `environ`, of the tools `which` finds (each command it runs,
    "<path> <args>", answered from `runs` with exit 0), and which __deps roots of the case tree (relative)
    it records as having an entry, must be `want_env`, `want_tools` (tool = output) and `want_dirs`.
    No other tool is found (sysctl on macOS included) and no process starts."""
    meta = tomllib.loads((ctx.case / "probe.toml").read_text(encoding="utf-8"))
    started, popen, runs, unknown = [], subprocess.Popen, meta.get("runs", {}), []

    def refuse(args, *a, **k):
        started.append(args)
        raise OSError("no process may start in this fixture")

    def run(path, args, timeout=0):
        command = " ".join([path, *args])
        if command not in runs:
            unknown.append(command)
        return (0, runs[command]) if command in runs else (None, "not in runs")
    subprocess.Popen = refuse
    try:
        host = preflight.probe(environ=meta.get("environ", {}), repo=ctx.root, which=meta.get("which", {}).get, run=run)
    finally:
        subprocess.Popen = popen
    if started or unknown:
        return [f"probe() started {started}" if started else f"probe() ran {unknown}, which runs does not answer"]
    env, root = host["env"], ctx.root.as_posix()
    dirs = sorted(d[len(root) + 1:] for d in host["dirs"])
    tools = {exe: t["output"] for exe, t in host["tools"].items()}
    want = {k: meta.get(f"want_{k}", {}) for k in ("env", "tools")}
    return ([] if env == want["env"] else [f"the probe keeps env {env}, not {want['env']}"]) + (
        [] if tools == want["tools"] else [f"the probe records tools {tools}, not {want['tools']}"]) + (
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
    # The results entry keeps every version a met or reported row found, each under its own key.
    entry = preflight.results_entry(host, rows, code)
    lost = [f"{r.name} {r.version}" for r in rows if r.ok is not False and r.name and r.version not in ("-", "?", "")
            and entry["toolchain"].get(r.name) != r.version]
    if lost or entry["exit_code"] != code:
        missing.append(f"the results entry loses {', '.join(lost) or f'exit code {code}'}")
    for name, version in host.get("want_versions", {}).items():
        if entry["toolchain"].get(name) != version:
            missing.append(f"the results entry records {name} {entry['toolchain'].get(name)}, not {version}")
    return missing
