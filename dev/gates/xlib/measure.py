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
"""Run a command and measure it: wall time and exit status from GNU time, peak memory two ways.

- `max_rss_kib`: GNU time's "Maximum resident set size", the largest RSS of one process (the
  command or one of the descendants it waited for); not the sum of parallel jobs.
- `tree_rss_peak_kib`: the largest sum of RSS over the command's process tree (and the trees of
  `roots`, such as a Bazel server), sampled every `SAMPLE_S` seconds; a peak shorter than that
  can be missed, and pages shared by processes (the compiler binary) count once per process, so
  it overstates the memory a parallel build needs. Linux only (/proc); None elsewhere.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

SAMPLE_S = 0.5
GNU_TIME = "/usr/bin/time"


@dataclass
class Step:
    name: str
    cmd: list[str]
    cwd: str
    exit_code: int | None
    wall_s: float | None
    max_rss_kib: int | None
    tree_rss_peak_kib: int | None
    log: str

    def as_dict(self) -> dict:
        d = asdict(self)
        d["cmd"] = shlex.join(self.cmd)
        return d


def parse_gnu_time(text: str) -> dict:
    """Exit status, wall seconds and max RSS (KiB) from the output of `time -v`; missing ones are None."""
    out: dict = {"exit_code": None, "wall_s": None, "max_rss_kib": None}
    m = re.search(r"^\s*Exit status:\s*(-?\d+)\s*$", text, re.M)
    if m:
        out["exit_code"] = int(m.group(1))
    m = re.search(r"^\s*Elapsed \(wall clock\) time \(h:mm:ss or m:ss\):\s*(\S+)\s*$", text, re.M)
    if m:
        secs = 0.0
        for part in m.group(1).split(":"):
            secs = secs * 60 + float(part)
        out["wall_s"] = round(secs, 2)
    m = re.search(r"^\s*Maximum resident set size \(kbytes\):\s*(\d+)\s*$", text, re.M)
    if m:
        out["max_rss_kib"] = int(m.group(1))
    return out


def _tree_rss_kib(roots: list[int], page_kib: int) -> int:
    """Sum of RSS of the processes in the trees under roots, from /proc."""
    parent: dict[int, int] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = Path(f"/proc/{entry}/stat").read_text()
        except OSError:
            continue
        # The command name is in parentheses and may hold spaces; ppid is the second field after it.
        fields = stat[stat.rfind(")") + 2:].split()
        if len(fields) > 1:
            parent[int(entry)] = int(fields[1])
    keep = set(r for r in roots if r in parent)
    changed = True
    while changed:
        changed = False
        for pid, ppid in parent.items():
            if ppid in keep and pid not in keep:
                keep.add(pid)
                changed = True
    total = 0
    for pid in keep:
        try:
            total += int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * page_kib
        except (OSError, IndexError, ValueError):
            continue
    return total


class _Sampler(threading.Thread):
    def __init__(self, roots: list[int]):
        super().__init__(daemon=True)
        self.roots, self.peak, self.stop = roots, 0, threading.Event()
        self.page_kib = os.sysconf("SC_PAGE_SIZE") // 1024

    def run(self):
        while not self.stop.is_set():
            self.peak = max(self.peak, _tree_rss_kib(self.roots, self.page_kib))
            self.stop.wait(SAMPLE_S)


def timed(name: str, cmd: list[str], cwd: Path, log: Path, env: dict | None = None,
          roots: tuple[int, ...] = ()) -> Step:
    """Run cmd under GNU time with stdout and stderr appended to log; never raises on a failing command."""
    log.parent.mkdir(parents=True, exist_ok=True)
    fd, tfile = tempfile.mkstemp(prefix="x-time-")
    os.close(fd)
    linux = Path("/proc/self/stat").exists()
    start = time.monotonic()
    with open(log, "ab") as out:
        out.write(f"$ (cd {cwd} && {shlex.join(cmd)})\n".encode())
        out.flush()
        try:
            proc = subprocess.Popen([GNU_TIME, "-v", "-o", tfile, *cmd], cwd=cwd, env=env, stdout=out,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        except OSError as e:
            out.write(f"cannot start: {e}\n".encode())
            os.unlink(tfile)
            return Step(name, cmd, str(cwd), None, None, None, None, str(log))
        sampler = _Sampler([proc.pid, *roots]) if linux else None
        if sampler:
            sampler.start()
        code = proc.wait()
        if sampler:
            sampler.stop.set()
            sampler.join()
    wall = round(time.monotonic() - start, 2)
    parsed = parse_gnu_time(Path(tfile).read_text(encoding="utf-8", errors="replace"))
    os.unlink(tfile)
    # GNU time exits with the command's status, and with 127 when the command cannot start.
    return Step(name, cmd, str(cwd), code, parsed["wall_s"] if parsed["wall_s"] is not None else wall,
                parsed["max_rss_kib"], sampler.peak if sampler else None, str(log))


def _read(path: str) -> str | None:
    """A file's text, stripped; bytes that are not UTF-8 (a thread name may hold any) become U+FFFD."""
    try:
        return Path(path).read_bytes().decode("utf-8", "replace").strip()
    except OSError:
        return None


def cpu_list(cpus) -> str:
    """CPU numbers as ranges, as Linux writes them: 0-95,192-287."""
    out, run = [], []
    for c in sorted(set(cpus)):
        if run and c == run[-1] + 1:
            run.append(c)
            continue
        if run:
            out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
        run = [c]
    if run:
        out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
    return ",".join(out)


def _cgroup(proc: str) -> str:
    """The cgroup v2 path of /proc/<pid> or /proc/<pid>/task/<tid>: the bytes after `0::` up to LF, as UTF-8
    with surrogateescape (os.fsdecode on Linux), so no byte is lost or merged (colons, U+2028, trailing
    spaces, bytes not UTF-8)."""
    try:
        raw = Path(proc, "cgroup").read_bytes()
    except OSError:
        return ""
    line = next((s for s in raw.split(b"\n") if s.startswith(b"0::")), b"0::")
    return line[3:].decode("utf-8", "surrogateescape")


def _cgroup_cpus(group: str) -> str | None:
    """Effective CPUs of a cgroup v2 path: of its nearest ancestor with the cpuset controller, as the kernel
    applies them."""
    parts = [p for p in group.split("/") if p]
    for n in range(len(parts), -1, -1):
        cpus = _read("/sys/fs/cgroup/" + "/".join(parts[:n]) + ("/" if n else "") + "cpuset.cpus.effective")
        if cpus is not None:
            return cpus
    return None


def _allowed(proc: Path) -> set[int]:
    """Cpus_allowed_list of a /proc/<pid> or /proc/<pid>/task/<tid> directory."""
    status = _read(str(proc / "status")) or ""
    return _cpus(next((s.split(":", 1)[1] for s in status.split("\n") if s.startswith("Cpus_allowed_list:")), ""))


def _cpus(text: str) -> set[int]:
    out: set[int] = set()
    for part in filter(None, text.strip().split(",")):
        lo, _, hi = part.partition("-")
        out.update(range(int(lo), int(hi or lo) + 1))
    return out


# Kubernetes on the T0 runner: its pods' slice and its services (dev/rust-migration/tracers/T0.md, Runners).
KUBE_CGROUPS = ("/kubepods.slice", "/system.slice/kubelet.service", "/system.slice/containerd.service",
                "/system.slice/etcd.service")
APT_TIMERS = ("apt-daily.timer", "apt-daily-upgrade.timer")
# Top-level cgroups a benchmark window sets (owner decision D8, plan.md B6); onedalbench.slice runs x bench.
SLICES = ("system.slice", "user.slice", "init.scope", "kubepods.slice", "onedalbench.slice")
PF_KTHREAD = 0x00200000


def host_conditions() -> dict:
    """Host state recorded with each measurement (read only): frequency policy and uncore limits per CPU
    or domain, SMT, load, the CPUs Kubernetes processes may run on and last ran on, whether the apt
    timers that start unattended upgrades are active, automatic NUMA balancing, the default IRQ
    affinity, the effective CPUs of the top-level cgroups a window sets (SLICES; None if absent), this
    process's cgroup and its effective CPUs, and the CPUs any user-space thread outside that cgroup may
    run on (affinity is per thread). The tuning of a benchmark window shows here."""
    cpu = Path("/sys/devices/system/cpu")

    def per_cpu(leaf: str) -> dict:
        """Value of cpuN/cpufreq/<leaf> -> the CPUs that have it."""
        by: dict[str, list[int]] = {}
        for p in cpu.glob(f"cpu[0-9]*/{leaf}"):
            v = _read(str(p))
            if v is not None:
                by.setdefault(v, []).append(int(p.parent.parent.name[3:]))
        return {v: cpu_list(c) for v, c in sorted(by.items())}
    services: dict[str, list[int]] = {}
    kube: set[int] = set()
    own = _cgroup("/proc/self")
    foreign: set[int] = set()
    for comm in Path("/proc").glob("[0-9]*/comm"):
        name = _read(str(comm)) or ""
        stat = _read(str(comm.parent / "stat")) if name.startswith(("kube", "etcd", "containerd", "calico")) else None
        if stat:
            # Field 39 of /proc/<pid>/stat: the CPU the process last ran on.
            services.setdefault(name, []).append(int(stat[stat.rfind(")") + 2:].split()[36]))
        group = _cgroup(str(comm.parent))
        if group.startswith(KUBE_CGROUPS):
            kube |= _allowed(comm.parent)
        pstat = _read(str(comm.parent / "stat")) or ""
        fields = pstat[pstat.rfind(")") + 2:].split()
        # Field 9 of /proc/<pid>/stat: the flags; kernel threads stay where the kernel puts them.
        if len(fields) > 6 and not int(fields[6]) & PF_KTHREAD:
            for task in comm.parent.glob("task/[0-9]*"):
                if _cgroup(str(task)) != own:
                    foreign |= _allowed(task)
    uncore = {d.name: [_read(str(d / "min_freq_khz")), _read(str(d / "max_freq_khz"))]
              for d in sorted((cpu / "intel_uncore_frequency").glob("uncore[0-9]*"))}
    timers = {t: capture(["systemctl", "is-active", t], stdout_only=True)[1].strip() for t in APT_TIMERS}
    uptime = _read("/proc/uptime")
    return {"governors": per_cpu("cpufreq/scaling_governor"), "epp": per_cpu("cpufreq/energy_performance_preference"),
            "uncore_khz": uncore, "no_turbo": _read(str(cpu / "intel_pstate/no_turbo")),
            "smt_active": _read(str(cpu / "smt/active")), "loadavg": _read("/proc/loadavg"),
            "uptime_s": float(uptime.split()[0]) if uptime else None, "kernel": os.uname().release if hasattr(os, "uname") else None,
            "kubernetes_cpus": cpu_list(kube), "apt_timers": timers,
            "numa_balancing": _read("/proc/sys/kernel/numa_balancing"),
            "irq_default_affinity": _read("/proc/irq/default_smp_affinity"),
            "slice_cpus": {s: _cgroup_cpus(s) if Path(f"/sys/fs/cgroup/{s}").is_dir() else None for s in SLICES},
            "own_cgroup": own, "own_cpus": _cgroup_cpus(own),
            "foreign_cpus": cpu_list(foreign),
            "services_last_cpu": {k: sorted(v) for k, v in sorted(services.items())},
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def capture(cmd: list[str], cwd: Path | None = None, env: dict | None = None, timeout: int = 600,
            stdout_only: bool = False) -> tuple[int | None, str]:
    """(exit status, stdout and stderr, or stdout only) of a short query; status None if it did not start."""
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"error: {e}"
    return proc.returncode, (proc.stdout + (b"" if stdout_only else proc.stderr)).decode("utf-8", "replace")
