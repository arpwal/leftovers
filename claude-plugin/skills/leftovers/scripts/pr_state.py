"""Pull-request state per branch, from GitHub through `gh`. Read-only.

One bulk `gh pr list --state all` call per repository, then one `--head`
query for each branch the bulk list missed (older PRs). Without gh, or for
a repo not on GitHub, callers fall back to git-only checks.
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from common import parallel, run, which

FIELDS = "number,state,headRefName,headRefOid,mergedAt"
BULK_LIMIT = 2000
FALLBACK_LIMIT = 40


def gh_json(args: List[str], timeout: float = 90) -> Optional[list]:
    code, out = run(["gh"] + args, timeout=timeout)
    if code != 0:
        return None
    try:
        return json.loads(out or "[]")
    except json.JSONDecodeError:
        return None


def bulk(slug: str) -> Optional[List[Dict]]:
    return gh_json(["pr", "list", "-R", slug, "--state", "all", "--limit", str(BULK_LIMIT), "--json", FIELDS])


def for_branch(slug: str, branch: str) -> List[Dict]:
    return gh_json(["pr", "list", "-R", slug, "--state", "all", "--head", branch, "--json", FIELDS], 30) or []


def pr_map(slug: Optional[str], branches: List[str]) -> Optional[Dict[str, List[Dict]]]:
    """branch -> its PRs (newest first). None means 'unknown: use git only'."""
    if not slug or not which("gh"):
        return None
    prs = bulk(slug)
    if prs is None:
        return None
    by_branch: Dict[str, List[Dict]] = {}
    for pr in prs:
        by_branch.setdefault(pr["headRefName"], []).append(pr)
    missing = [b for b in branches if b not in by_branch][:FALLBACK_LIMIT]
    for branch, found in zip(missing, parallel(lambda b: for_branch(slug, b), missing, workers=6)):
        by_branch[branch] = found
    return by_branch


def per_branch(slug: Optional[str], branches: List[str]) -> Optional[Dict[str, List[Dict]]]:
    """Fresh PR state for a few branches (clean.py re-checks right before removal)."""
    if not slug or not which("gh"):
        return None
    found = parallel(lambda b: gh_json(["pr", "list", "-R", slug, "--state", "all", "--head", b,
                                        "--json", FIELDS], 30), branches, workers=6)
    if any(f is None for f in found):
        return None   # GitHub didn't answer: treat PR state as unknown
    return dict(zip(branches, found))


def summarize(prs: Optional[List[Dict]]) -> Optional[Dict]:
    """The PR that decides a worktree: any open one, else the newest merged, else the newest closed."""
    if not prs:
        return None
    for state in ("OPEN", "MERGED", "CLOSED"):
        match = [p for p in prs if p.get("state") == state]
        if match:
            pr = max(match, key=lambda p: p.get("number", 0))
            return {"state": state, "number": pr.get("number"), "head": pr.get("headRefOid")}
    return None
