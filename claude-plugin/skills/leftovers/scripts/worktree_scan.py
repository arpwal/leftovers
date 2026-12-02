#!/usr/bin/env python3
"""Git worktrees and which can go. Read-only.

  worktree_scan.py [--json] [--save FILE] [--root DIR ...] [--repo DIR ...] [--no-size] [--no-gh]

Finds repositories under your code folders (or --root / --repo), lists every
worktree, and groups them:
  SAFE    work is on the default branch (merged PR, merged, or squash-merged),
          nothing uncommitted or untracked, no open PR, nothing running in it
  REVIEW  closed-unmerged PR, no PR and not on main, untracked files only,
          or changed in the last 2 hours
  KEEP    uncommitted changes, open PR, a process working in it, locked,
          the main checkout, or your current folder
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

import git_facts  # noqa: E402
from common import GROUPS, HOME, emit, human, log, parallel, table  # noqa: E402
from proc_table import Proc, snapshot  # noqa: E402
from worktree_inspect import context_for, inspect  # noqa: E402


def repos_to_scan(args: argparse.Namespace, procs: Dict[int, Proc]) -> List[str]:
    """--repo wins; else --root folders; else the default code folders plus where processes work."""
    if args.repo:
        found = [git_facts.repo_of_folder(os.path.abspath(r)) for r in args.repo]
        return sorted({r for r in found if r})
    if args.root:
        return git_facts.find_repos([os.path.abspath(r) for r in args.root])
    cwds = [p.cwd for p in procs.values() if p.cwd] + [os.getcwd()]
    return git_facts.find_repos(git_facts.default_roots(), cwds)


def scan_repo(repo: str, args: argparse.Namespace, procs: Dict[int, Proc]) -> List[Dict]:
    trees = git_facts.list_worktrees(repo)
    branches = [t["branch"] for t in trees if t["branch"] and not t["is_main"]]
    if len(trees) <= 1:
        return []   # a repo with no linked worktrees has nothing to clean
    ctx = context_for(repo, branches, use_gh=not args.no_gh)
    return parallel(lambda t: inspect(t, ctx, procs, measure=not args.no_size), trees, workers=6)


def scan(args: argparse.Namespace) -> Dict:
    started = time.time()
    procs = snapshot()
    repos = repos_to_scan(args, procs)
    log(f"worktree_scan: {len(repos)} repositories")
    trees = [t for found in parallel(lambda r: scan_repo(r, args, procs), repos, workers=4) for t in found]
    return {"repos": repos, "worktrees": trees, "elapsed_s": round(time.time() - started, 1)}


def short(path: str) -> str:
    return path.replace(str(HOME), "~")


def row(n: int, t: Dict) -> List[str]:
    size = human(t["bytes"]) + ("" if t["complete"] else "+") if not t["is_main"] else "-"
    pr = t.get("pr") or {}
    pr_text = f"#{pr['number']} {pr['state'].lower()}" if pr else ("-" if t.get("prs_known") else "?")
    return [str(n), short(t["path"]), t.get("branch") or "(detached)", size, pr_text, t["reason"]]


def text(data: Dict) -> str:
    out = [f"{len(data['worktrees'])} worktrees in {len(data['repos'])} repositories, "
           f"scanned in {data['elapsed_s']}s."]
    for group in GROUPS:
        trees = sorted([t for t in data["worktrees"] if t["group"] == group], key=lambda t: -(t["bytes"] or 0))
        total = sum(t["bytes"] or 0 for t in trees)
        out += ["", f"{group} ({len(trees)}, {human(total)})",
                table([row(i + 1, t) for i, t in enumerate(trees)], ["#", "path", "branch", "size", "PR", "why"])]
    out += ["", "Removal is `git worktree remove` without --force: git refuses anything uncommitted. "
                "Branches are kept."]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--save", metavar="FILE", help="also write the JSON here (for make_plan.py)")
    parser.add_argument("--root", action="append", help="folder to search for repositories (repeatable)")
    parser.add_argument("--repo", action="append", help="one repository to scan (repeatable)")
    parser.add_argument("--no-size", action="store_true", help="skip du (faster)")
    parser.add_argument("--no-gh", action="store_true", help="don't ask GitHub; git-only checks")
    args = parser.parse_args()
    emit(scan(args), args.json, text, args.save)


if __name__ == "__main__":
    main()
