#!/usr/bin/env python3
"""Builds plan.json for clean.py from saved scan results.

  make_plan.py --scan disk.json --scan wt.json [--scan procs.json] \\
               [--safe] [--review ID ...] [--review-all] [--only ID ...] [--exclude ID ...] \\
               [--kinds wt,cache,...] -o plan.json [--json]

--safe        every SAFE item the scans found (what the user approved as "all safe")
--review ID   one REVIEW item the user approved by name (repeatable); --review-all for all
--only ID     just these ids (SAFE, or REVIEW together with --review)
KEEP items are never written, whatever is asked. REVIEW items carry
"review_ok": true so clean.py knows a person approved them.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import KEEP, REVIEW, SAFE, emit, human, table  # noqa: E402


def scan_items(paths: List[str]) -> List[Dict]:
    """Items from disk_scan (items), worktree_scan (worktrees) and procs_scan (items) JSON."""
    found = []
    for path in paths:
        data = json.loads(Path(path).read_text())
        found += data.get("items", []) + data.get("worktrees", [])
    return found


def wanted(item: Dict, args: argparse.Namespace) -> bool:
    kind = item["id"].split(":", 1)[0]
    if item["group"] == KEEP or (args.kinds and kind not in args.kinds) or item["id"] in args.exclude:
        return False
    if args.only and item["id"] not in args.only:
        return False
    if item["group"] == SAFE:
        return args.safe or item["id"] in args.only
    return item["group"] == REVIEW and (args.review_all or item["id"] in args.review)


def plan_entry(item: Dict) -> Dict:
    entry = {"id": item["id"], "review_ok": item["group"] == REVIEW, "group": item["group"],
             "bytes": item.get("bytes"), "reason": item.get("reason")}
    if item.get("repo"):
        entry["repo"] = item["repo"]
    return entry


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scan", action="append", required=True, help="a scan's --json output file")
    parser.add_argument("--safe", action="store_true", help="include every SAFE item")
    parser.add_argument("--review", action="append", default=[], help="a REVIEW id the user approved")
    parser.add_argument("--review-all", action="store_true", help="include every REVIEW item")
    parser.add_argument("--only", action="append", default=[], help="limit to these ids")
    parser.add_argument("--exclude", action="append", default=[], help="leave these ids out")
    parser.add_argument("--kinds", type=lambda s: s.split(","), default=[], help="e.g. wt,cache,claude-tmp")
    parser.add_argument("-o", "--out", required=True, help="where to write plan.json")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    items = [plan_entry(i) for i in scan_items(args.scan) if wanted(i, args)]
    known = {i["id"] for i in scan_items(args.scan)}
    missing = [i for i in args.only + args.review if i not in known]
    Path(args.out).write_text(json.dumps({"items": items}, indent=2))
    summary = {"plan": args.out, "items": len(items), "bytes": sum(i["bytes"] or 0 for i in items),
               "unknown_ids": missing}
    emit(summary, args.json, lambda s: "\n".join(
        [f"Wrote {s['plan']}: {s['items']} items, about {human(s['bytes'])}.",
         table([[i["id"][-80:], i["group"], human(i["bytes"])] for i in items], ["id", "group", "size"])]
        + ([f"Not in the scans (ignored): {', '.join(missing)}"] if missing else [])))


if __name__ == "__main__":
    main()
