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
"""Results JSON (charter): one dev/gates/results/<tracer or slice>.json, one entry per gate, each with
its gate, status, SHA, toolchain and exit code (the results check reads these keys).

A gate's entry has one place: the results file of its tracer, or with scratch the file of the same
name under SCRATCH, which no gate or check reads. Every write replaces the gate's entry atomically,
through a temporary `.<file>.*.tmp` of its own beside it, under the lock `.<file>.lock` (both
ignored by git, so what a killed write leaves dirties nothing).
"""

from __future__ import annotations

import contextlib
import datetime
import errno
import json
import math
import os
import tempfile
from pathlib import Path

from .core import REPO, GateError, git

if os.name == "nt":
    import msvcrt
else:
    import fcntl

RESULTS = "dev/gates/results"
BASELINES = "dev/gates/baselines"
SCRATCH = "__work_t0/scratch"
# The tracer in progress: x build, x test and x bench write its results file; earlier ones stay as they ran.
CURRENT = "T1"
# started: the verb has begun and not finished; an entry that stays so is a run that stopped (exit 1).
STATUSES = ("passed", "failed", "started")
LOCK_TRIES = 6  # on Windows, a minute of waiting for another writer


def location(name: str, scratch: bool = False, repo: Path = REPO) -> Path:
    return repo / (SCRATCH if scratch else RESULTS) / f"{name}.json"


def _no_constant(name: str):
    raise ValueError(f"{name} is not JSON")


def _finite(text: str) -> float:
    x = float(text)
    if not math.isfinite(x):
        raise ValueError(f"{text} is not a finite number")
    return x


def load(text: str):
    """Strict JSON, what json.dumps(allow_nan=False) can write back: NaN, Infinity and a number too large
    for a float (1e400 reads as inf), which json reads by default, are refused like any other non-JSON."""
    return json.loads(text, parse_constant=_no_constant, parse_float=_finite)


def acquire(lock, where: str) -> None:
    """Call lock() until it holds: again while another writer holds the lock (EDEADLOCK, which
    msvcrt's LK_LOCK raises after its own 10 s of retries), at most LOCK_TRIES times; GateError on
    any other error or when the tries run out."""
    for attempt in range(LOCK_TRIES):
        try:
            lock()
            return
        except OSError as e:
            if e.errno != errno.EDEADLOCK or attempt == LOCK_TRIES - 1:
                raise GateError(f"cannot lock {where}: {e}") from e


@contextlib.contextmanager
def locked(path: Path):
    """Hold the OS lock of `.<file>.lock` beside path: the read, change and rename of one results file
    never interleave with another writer's, so none puts back an entry another replaced. The OS
    releases the lock of a process that dies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(f".{path.name}.lock"), "a+b") as f:
        if os.name == "nt":
            acquire(lambda: msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1), f.name)
        else:
            fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


def record(name: str, gate: str, status: str, toolchain: dict, data: dict | None = None, scratch: bool = False,
           repo: Path = REPO) -> Path:
    """Replace the entry of gate in the results file of name with one of this status (exit 0 only for
    passed), written as strict JSON to a temporary file renamed over it, under the file's lock; a file
    that is not strict JSON is replaced whole. The SHA is HEAD, `dirty` whether tracked files other
    than the gates' own outputs (results, baselines) differ from it."""
    if status not in STATUSES:
        raise ValueError(f"status {status!r}")
    path = location(name, scratch, repo)
    dirty = bool(git("status", "--porcelain", "--untracked-files=no", "--", ".", f":(exclude){RESULTS}",
                     f":(exclude){BASELINES}", cwd=repo).strip())
    entry = {"gate": gate, "status": status, "sha": git("rev-parse", "HEAD", cwd=repo).strip(), "dirty": dirty,
             "toolchain": toolchain, "exit_code": 0 if status == "passed" else 1,
             "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "data": data or {}}
    json.dumps(entry, allow_nan=False)  # data that is not strict JSON fails here, before the file is touched
    with locked(path):
        try:
            doc = load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
        if not (isinstance(doc, dict) and isinstance(doc.get("entries"), list)):
            doc = {"name": name, "entries": []}
        doc["entries"] = [e for e in doc["entries"] if not (isinstance(e, dict) and e.get("gate") == gate)] + [entry]
        text = json.dumps(doc, indent=2, allow_nan=False) + "\n"
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as f:
            f.write(text)
        os.replace(f.name, path)
    return path
