"""Rules that pick likely-leftover processes. Ported from the Leftovers app
(`Classification/LeakDetector.swift`, `AncestryIndex.swift`,
`Agents/ToolServerLabel.swift`). Read-only.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Set

from common import run
from proc_table import Proc

DEV_RUNTIMES = {"node", "next-server", "npm", "npx", "pnpm", "yarn", "bun", "deno", "ruby", "java", "uvicorn",
                "gunicorn", "vite", "esbuild", "tsc", "uv", "uvx", "tsx", "ts-node"}
AGENTS = {"claude", "codex", "gemini", "cursor-agent", "aider", "opencode"}
DETACHED_MIN_AGE = 12 * 3600
IDLE_CPU = 1.0
TMP_PREFIXES = ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")


def is_dev_runtime(proc: Proc) -> bool:
    return proc.name in DEV_RUNTIMES or proc.name.lower().startswith("python")


def launchd_pids() -> Set[int]:
    """PIDs launchd runs as services (LaunchAgents, brew services): never leftovers."""
    _, out = run(["launchctl", "list"], timeout=10)
    return {int(line.split("\t", 1)[0]) for line in out.splitlines()[1:] if line.split("\t", 1)[0].isdigit()}


def listening_ports() -> Dict[int, List[str]]:
    """pid -> TCP ports it listens on (this user's processes)."""
    _, out = run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-a", "-u", str(os.getuid()), "-Fpn"], timeout=20)
    ports: Dict[int, List[str]] = {}
    pid = None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            port = line.rsplit(":", 1)[-1]
            if port not in ports.setdefault(pid, []):
                ports[pid].append(port)
    return ports


def agent_of(proc: Proc, procs: Dict[int, Proc]) -> Optional[Proc]:
    """The nearest ancestor that is a coding-agent session."""
    current, seen = procs.get(proc.ppid), 0
    while current and seen < 30:
        if current.name in AGENTS or current.name.startswith("claude"):
            return current
        current, seen = procs.get(current.ppid), seen + 1
    return None


def is_detached(proc: Proc, procs: Dict[int, Proc]) -> bool:
    """Its ancestry ends at launchd in a dev runtime: the terminal or agent is gone.

    An app bundle on the way up owns it, and an ancestor we can't read proves
    nothing, so both count as attached (the app's AncestryIndex rule).
    """
    current = proc
    for _ in range(20):
        if ".app/Contents/" in current.args:
            return False
        if current.ppid <= 1:
            return is_dev_runtime(current)
        parent = procs.get(current.ppid)
        if parent is None:
            return False
        current = parent
    return False


def tool_server_label(proc: Proc) -> Optional[str]:
    """'npm exec @scope/foo-mcp@1.2' -> 'foo-mcp'; None if not an MCP server."""
    for part in proc.args.split()[:6]:
        if "mcp" in part.lower() and not part.startswith("-"):
            name = os.path.basename(part.rstrip("/"))
            return re.sub(r"@[\w.^~-]+$", "", name) or name
    return None


def postgres_data_dir(proc: Proc) -> Optional[str]:
    """The -D folder of a postmaster (a postgres whose parent is not postgres)."""
    match = re.search(r"\s-D\s+(\S+)", proc.args)
    return match.group(1) if proc.name == "postgres" and match else None


def verdict(proc: Proc, procs: Dict[int, Proc], services: Set[int]) -> Optional[tuple]:
    """(group, reason) for a likely leftover, or None for an ordinary process."""
    if proc.uid != os.getuid() or proc.pid in services or not is_dev_runtime(proc):
        return None
    if proc.cwd and proc.cwd != "/" and not os.path.exists(proc.cwd):
        return "SAFE", f"Its folder was deleted ({proc.cwd})"
    if not is_detached(proc, procs):
        return None
    idle = proc.cpu < IDLE_CPU
    hours = proc.age / 3600
    if idle and proc.age >= DETACHED_MIN_AGE:
        return "SAFE", f"Orphaned: its terminal or agent is gone, idle, {hours:.0f} h old"
    return "REVIEW", f"Orphaned {hours:.1f} h ago" + ("" if idle else f", still busy ({proc.cpu:.0f}% CPU)")
