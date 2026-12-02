"""Decides SAFE / REVIEW / KEEP for one worktree from its facts.

Shared by worktree_scan.py and clean.py, so a worktree is judged by the
same rules at scan time and again right before removal. Ported from the
Leftovers app's `WorktreeJudge`, made stricter: an open PR or a running
process always keeps a worktree, and 'probably done' (quiet but not on
main) is REVIEW, never SAFE.
"""
from __future__ import annotations

import time
from typing import Dict, Tuple

from common import KEEP, REVIEW, SAFE

RECENT_SECONDS = 2 * 3600


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def keep_reason(f: Dict) -> str:
    """Why a worktree must stay, or '' when nothing forces it."""
    if f.get("is_main"):
        return "Main checkout"
    if f.get("is_cwd"):
        return "Your current folder"
    if f.get("prunable"):
        return ""
    if f.get("locked"):
        return "Locked (git worktree lock)"
    if f.get("tracked") is None:
        return "Couldn't read git status"
    if f["tracked"]:
        return plural(f["tracked"], "uncommitted change")
    if f.get("orphan_commits"):
        return "Detached HEAD with commits on no branch (removing it would lose them)"
    if f.get("users"):
        return "In use by " + ", ".join(f["users"][:3])
    pr = f.get("pr")
    if pr and pr["state"] == "OPEN":
        return f"Open PR #{pr['number']}"
    if f.get("pr_error"):
        return "Couldn't read its PR state from GitHub (gh failed)"
    return ""


def landed_reason(f: Dict) -> str:
    """Why the work is already on the default branch, or ''."""
    pr = f.get("pr")
    if pr and pr["state"] == "MERGED" and f.get("head_in_pr"):
        return f"PR #{pr['number']} merged"
    if f.get("in_main"):
        return "Already on main" + (f" (PR #{pr['number']} closed)" if pr and pr["state"] == "CLOSED" else "")
    if f.get("squash"):
        return "Squash-merged into main (git cherry)"
    return ""


def review_reason(f: Dict) -> str:
    """Why a person should decide."""
    pr = f.get("pr")
    if pr and pr["state"] == "MERGED":
        return f"New commits after merged PR #{pr['number']}"
    if pr and pr["state"] == "CLOSED":
        return f"PR #{pr['number']} closed without merging"
    days = f.get("last_commit_days")
    quiet = f", last commit {days:.0f} days ago" if days is not None else ""
    return ("Not on main, no PR" if f.get("prs_known") else "Not on main (PR state unknown)") + quiet


def judge(f: Dict, now: float = None) -> Tuple[str, str]:
    """(group, reason) for one worktree's facts."""
    now = now or time.time()
    reason = keep_reason(f)
    if reason:
        return KEEP, reason
    if f.get("prunable"):
        return SAFE, "Folder is gone; `git worktree prune` clears the entry"
    if f.get("untracked"):
        return REVIEW, plural(f["untracked"], "untracked file") + " (git won't remove it; nothing is forced)"
    if f.get("touched") and now - f["touched"] < RECENT_SECONDS:
        return REVIEW, "Changed in the last 2 hours"
    landed = landed_reason(f)
    return (SAFE, landed) if landed else (REVIEW, review_reason(f))
