#!/usr/bin/env python3
"""Where the disk space goes, and what can be cleared. Read-only.

  disk_scan.py [--json] [--save FILE] [--budget SECONDS] [--no-top] [--no-claude-tmp]

Groups every finding as SAFE (rebuilds itself, nothing using it), REVIEW
(costly to get back, or not regenerable) or KEEP (in use, or never cleaned
by script). Item ids feed make_plan.py and clean.py.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import disk_extras  # noqa: E402
import chrome_clones  # noqa: E402
import system_scan  # noqa: E402
import topdirs  # noqa: E402
from catalog import CATALOG, Entry  # noqa: E402
from common import GROUPS, HOME, KEEP, df_root, du_many, emit, human, table, which  # noqa: E402
from proc_table import Proc, find_running, snapshot  # noqa: E402


def cache_group(entry: Entry, procs: Dict[int, Proc]) -> Tuple[str, str]:
    """SAFE/REVIEW from the catalog, KEEP when in use or the script can't clean it."""
    if entry.report_only:
        return KEEP, entry.risk
    user = find_running(set(entry.running), list(entry.patterns), procs)
    if user:
        return KEEP, f"In use by {user}"
    if entry.clean and not which(entry.clean[0]) and not entry.rm_ok:
        return KEEP, f"Needs `{entry.clean[0]}` to clean it safely"
    return entry.group, "Rebuilds itself" if entry.regenerable else "Not regenerable"


def how(entry: Entry) -> str:
    if entry.clean and which(entry.clean[0]):
        return " ".join(entry.clean)
    return "empty: " + ", ".join(p.replace(str(HOME), "~") for p in entry.abs_paths()) if entry.rm_ok else ""


def cache_items(procs: Dict[int, Proc]) -> List[Dict]:
    """Every catalog entry that holds something, sized in parallel."""
    paths = [p for e in CATALOG for p in e.abs_paths()]
    sizes = du_many(paths, timeout=60, workers=12)
    items = []
    for entry in CATALOG:
        measured = [sizes[p] for p in entry.abs_paths()]
        total = sum(s or 0 for s, _ in measured)
        if total < (1 << 20):
            continue
        group, reason = cache_group(entry, procs)
        items.append(disk_extras.item(f"cache:{entry.id}", entry.label, total, group, reason, entry.risk,
                                      how(entry), all(c for _, c in measured)))
    return items


def scan(args: argparse.Namespace) -> Dict:
    """Catalog, extras and the home overview all run at the same time."""
    started = time.time()
    procs = snapshot()
    jobs = [lambda: cache_items(procs), disk_extras.docker_items, disk_extras.simulator_items,
            disk_extras.snapshot_items, disk_extras.library_cache_items, chrome_clones.items]
    if not args.no_claude_tmp:
        jobs.append(lambda: disk_extras.claude_tmp_items(procs))
    with ThreadPoolExecutor(max_workers=len(jobs) + 1) as pool:
        top = pool.submit(lambda: [] if args.no_top else topdirs.top_dirs(budget=args.budget, limit=None))
        items = [i for found in pool.map(lambda job: job(), jobs) for i in found]
        every = top.result()
    df = df_root()
    home = sum(r["bytes"] for r in every)
    overview = None if args.no_top else system_scan.scan(home, df["used"], budget=args.budget)
    return {"df": df, "items": items, "top": every[:20], "home_bytes": home, "overview": overview,
            "elapsed_s": round(time.time() - started, 1)}


def rows_for(items: List[Dict]) -> List[List[str]]:
    """Claude temp folders collapse into one row per group; the rest one row each."""
    rows, temp = [], [i for i in items if i["id"].startswith("claude-tmp:")]
    for i in sorted([i for i in items if i not in temp], key=lambda i: i["bytes"] or 0, reverse=True):
        size = human(i["bytes"]) + ("" if i["complete"] else "+")
        rows.append([str(len(rows) + 1), i["id"], size, i["label"], i["reason"]])
    if temp:
        total = sum(i["bytes"] or 0 for i in temp)
        why = {"SAFE": "idle 3+ days", "REVIEW": "idle 1-3 days", "KEEP": "this or a live session, or used today"}
        rows.append([str(len(rows) + 1), "claude-tmp:*", human(total), f"{len(temp)} Claude temp folders",
                     why.get(temp[0]["group"], "")])
    return rows


def text(data: Dict) -> str:
    df = data["df"]
    out = [f"Disk: {human(df['free'])} free of {human(df['total'])} ({human(df['used'])} used). "
           f"Scanned in {data['elapsed_s']}s."]
    for group in GROUPS:
        items = [i for i in data["items"] if i["group"] == group]
        total = sum(i["bytes"] or 0 for i in items)
        out += ["", f"{group} ({len(items)} items, {human(total)})",
                table(rows_for(items), ["#", "id", "size", "what", "why"])]
    if data.get("overview"):
        out += ["", f"Where the {human(df['used'])} used goes (only your own account is ever cleaned):",
                system_scan.text(data["overview"])]
    if data["top"]:
        out += ["", f"Biggest folders in your home folder (top {len(data['top'])} of {human(data['home_bytes'])}):",
                topdirs.text(data["top"])]
    out += ["", "Sizes are du's estimate; APFS clones and snapshots can make the freed space smaller."]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--save", metavar="FILE", help="also write the JSON here (for make_plan.py)")
    parser.add_argument("--budget", type=float, default=90, help="seconds for the home-folder overview")
    parser.add_argument("--no-top", action="store_true", help="skip the home-folder overview")
    parser.add_argument("--no-claude-tmp", action="store_true", help="skip Claude Code temp folders")
    args = parser.parse_args()
    emit(scan(args), args.json, text, args.save)


if __name__ == "__main__":
    main()
