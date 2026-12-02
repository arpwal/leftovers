"""One read of the process table: ps for every process, lsof for working folders.

Read-only. Used by the process, worktree and disk scans, and re-read by
clean.py right before it acts.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from common import run

PS_FORMAT = "pid=,ppid=,uid=,rss=,pcpu=,etime=,lstart=,args="


@dataclass
class Proc:
    pid: int
    ppid: int
    uid: int
    rss: int            # bytes resident in RAM
    cpu: float          # percent
    age: float          # seconds alive
    started: int        # epoch seconds; with pid, identifies the process
    args: str
    cwd: Optional[str] = None
    children: List[int] = field(default_factory=list)

    @property
    def name(self) -> str:
        first = self.args.split(" ", 1)[0]
        return os.path.basename(first) or first

    @property
    def key(self) -> str:
        return f"{self.pid}@{self.started}"


def parse_etime(text: str) -> float:
    """'[[dd-]hh:]mm:ss' -> seconds."""
    days, _, rest = text.rpartition("-")
    parts = [int(p) for p in rest.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    hours, minutes, seconds = parts[-3:]
    return (int(days) if days else 0) * 86400 + hours * 3600 + minutes * 60 + seconds


def parse_lstart(text: str) -> int:
    """'Thu Oct 22 23:15:40 2026' -> epoch seconds (local time)."""
    return int(time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")))


def parse_ps_line(line: str) -> Optional[Proc]:
    parts = line.split(None, 11)
    if len(parts) < 12:
        return None
    try:
        return Proc(pid=int(parts[0]), ppid=int(parts[1]), uid=int(parts[2]), rss=int(parts[3]) * 1024,
                    cpu=float(parts[4]), age=parse_etime(parts[5]), started=parse_lstart(" ".join(parts[6:11])),
                    args=parts[11])
    except ValueError:
        return None


def read_ps(pids: Optional[List[int]] = None) -> Dict[int, Proc]:
    """Every process (or just pids), keyed by pid."""
    args = ["ps", "-ww", "-o", PS_FORMAT] + (["-p", ",".join(map(str, pids))] if pids else ["-ax"])
    _, out = run(args, timeout=20)
    procs = {}
    for line in out.splitlines():
        proc = parse_ps_line(line)
        if proc:
            procs[proc.pid] = proc
    return procs


def read_cwds() -> Dict[int, str]:
    """Working folder of every process of this user, from one lsof call."""
    _, out = run(["lsof", "-a", "-d", "cwd", "-Fpn", "-u", str(os.getuid())], timeout=30)
    cwds, pid = {}, None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            cwds[pid] = line[1:]
    return cwds


def snapshot(with_cwd: bool = True) -> Dict[int, Proc]:
    """ps + cwd + child links, in two subprocess calls."""
    procs = read_ps()
    if with_cwd:
        for pid, cwd in read_cwds().items():
            if pid in procs:
                procs[pid].cwd = cwd
    for proc in procs.values():
        if proc.ppid in procs:
            procs[proc.ppid].children.append(proc.pid)
    return procs


def users_of(folder: str, procs: Dict[int, Proc]) -> List[str]:
    """'name (pid)' for each process working in folder or below it."""
    folder = os.path.realpath(folder).rstrip("/")
    found = []
    for proc in procs.values():
        cwd = proc.cwd
        if cwd and (cwd == folder or cwd.startswith(folder + "/")):
            found.append(f"{proc.name} ({proc.pid})")
    return sorted(found)


def find_running(names: Set[str], patterns: List[str], procs: Dict[int, Proc]) -> Optional[str]:
    """First process whose name is in names, or whose argv contains a pattern.

    Patterns catch tools that run under another binary, such as
    `node .../bin/npm-cli.js` or `java ... GradleDaemon`.
    """
    me = os.getpid()
    for proc in procs.values():
        if proc.pid == me:
            continue
        if proc.name in names or any(p in proc.args for p in patterns):
            return f"{proc.name} ({proc.pid})"
    return None


def still_same(pid: int, started: int) -> Optional[Proc]:
    """The process if pid still belongs to the one started at `started`."""
    proc = read_ps([pid]).get(pid)
    return proc if proc and abs(proc.started - started) <= 1 else None
