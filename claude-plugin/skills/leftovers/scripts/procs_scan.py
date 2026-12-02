#!/usr/bin/env python3
"""Processes your apps and agents left running. Report only. Memory is RSS.

  procs_scan.py [--json] [--save FILE]

Finds: orphaned dev processes (node, python, bun...) whose terminal or agent
is gone, dev processes whose folder was deleted, dev servers listening on a
port, MCP servers that several agent sessions each run, and Postgres
clusters whose data folder is in a temp folder.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

import proc_rules as rules  # noqa: E402
from common import GROUPS, HOME, emit, human, table  # noqa: E402
from proc_table import Proc, snapshot  # noqa: E402


def entry(proc: Proc, group: str, reason: str, ports: List[str], kind: str) -> Dict:
    return {"id": f"proc:{proc.key}", "pid": proc.pid, "name": proc.name, "bytes": proc.rss, "group": group,
            "reason": reason, "kind": kind, "cwd": proc.cwd, "ports": ports, "age_h": round(proc.age / 3600, 1),
            "args": proc.args[:200]}


def leftovers(procs: Dict[int, Proc], ports: Dict[int, List[str]], services: set) -> List[Dict]:
    """Orphans and processes whose folder is gone; plus attached dev servers as KEEP."""
    found = []
    for proc in procs.values():
        decided = rules.verdict(proc, procs, services)
        if decided:
            found.append(entry(proc, decided[0], decided[1], ports.get(proc.pid, []), "orphan"))
        elif proc.pid in ports and rules.is_dev_runtime(proc) and proc.uid == os.getuid():
            owner = rules.agent_of(proc, procs)
            why = f"Dev server of {owner.name} ({owner.pid})" if owner else "Dev server started from a terminal"
            found.append(entry(proc, "KEEP", why, ports[proc.pid], "server"))
    return found


def postgres_clusters(procs: Dict[int, Proc]) -> List[Dict]:
    """Postmasters whose data folder is in a temp folder (test clusters)."""
    found = []
    for proc in procs.values():
        data = rules.postgres_data_dir(proc)
        if not data or not data.startswith(rules.TMP_PREFIXES) or proc.uid != os.getuid():
            continue
        item = entry(proc, "REVIEW", f"Test cluster in a temp folder: stop with `pg_ctl -D {data} stop -m fast`",
                     [], "postgres")
        item.update(id=f"pg:{data}", data_dir=data)
        found.append(item)
    return found


def duplicate_servers(procs: Dict[int, Proc]) -> List[Dict]:
    """MCP servers that more than one agent session runs its own copy of."""
    groups: Dict[str, Dict] = {}
    for proc in procs.values():
        label = rules.tool_server_label(proc)
        owner = rules.agent_of(proc, procs) if label else None
        if not label or not owner:
            continue
        g = groups.setdefault(label, {"name": label, "processes": 0, "sessions": set(), "bytes": 0})
        g["processes"] += 1
        g["sessions"].add(owner.pid)
        g["bytes"] += proc.rss
    dups = [dict(g, sessions=len(g["sessions"])) for g in groups.values() if len(g["sessions"]) > 1]
    return sorted(dups, key=lambda g: -g["bytes"])


def scan() -> Dict:
    procs = snapshot()
    ports, services = rules.listening_ports(), rules.launchd_pids()
    items = leftovers(procs, ports, services) + postgres_clusters(procs)
    return {"items": items, "duplicate_mcp_servers": duplicate_servers(procs),
            "total_rss": sum(p.rss for p in procs.values())}


def text(data: Dict) -> str:
    out = []
    for group in GROUPS:
        items = sorted([i for i in data["items"] if i["group"] == group], key=lambda i: -i["bytes"])
        rows = [[str(n + 1), i["id"], i["name"], human(i["bytes"]), ",".join(i["ports"]) or "-",
                 (i["cwd"] or "-").replace(str(HOME), "~")[-50:], i["reason"]] for n, i in enumerate(items)]
        out += [f"{group} ({len(items)}, {human(sum(i['bytes'] for i in items))} RSS)",
                table(rows, ["#", "id", "name", "rss", "ports", "folder", "why"]), ""]
    dups = data["duplicate_mcp_servers"]
    out += ["MCP servers that several agent sessions each run (close idle sessions to free them):",
            table([[d["name"], str(d["sessions"]), str(d["processes"]), human(d["bytes"])] for d in dups],
                  ["server", "sessions", "processes", "rss"])]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--save", metavar="FILE", help="also write the JSON here (for make_plan.py)")
    args = parser.parse_args()
    emit(scan(), args.json, text, args.save)


if __name__ == "__main__":
    main()
