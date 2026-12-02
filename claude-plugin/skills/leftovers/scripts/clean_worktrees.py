"""Removes planned worktrees after re-checking each one, a few at a time.
Never --force, never deletes a branch; one `git worktree prune` per
repository at the end.
"""
from __future__ import annotations

import os
from typing import Callable, Dict, List, Optional

import git_facts
from common import REVIEW, SAFE, parallel, run_err
from proc_table import snapshot
from worktree_inspect import context_for, inspect

Result = Dict


def find_tree(repo: str, path: str) -> Optional[Dict]:
    real = os.path.realpath(path)
    for tree in git_facts.list_worktrees(repo):
        if tree["path"] in (path, real) or os.path.realpath(tree["path"]) == real:
            return tree
    return None


def repo_for(item: Dict) -> Optional[str]:
    """The plan's repo, else the repo of the folder (if it still exists)."""
    path = item["id"][3:]
    if item.get("repo"):
        return item["repo"]
    return git_facts.repo_of_folder(path) if os.path.isdir(path) else None


def verify(item: Dict) -> Result:
    """Fresh facts and verdict for one planned worktree."""
    path = item["id"][3:]
    repo = repo_for(item)
    if not repo:
        return {"ok": False, "why": "can't find its repository"}
    tree = find_tree(repo, path)
    if not tree:
        return {"ok": False, "why": "git no longer lists it (already removed)", "skip": True}
    ctx = context_for(repo, [tree["branch"]] if tree["branch"] else [], bulk=False)
    facts = inspect(tree, ctx, snapshot(), measure=True)
    allowed = facts["group"] == SAFE or (facts["group"] == REVIEW and item.get("review_ok"))
    why = facts["reason"] if allowed else f"now {facts['group']}: {facts['reason']}"
    return {"ok": bool(allowed), "why": why, "repo": repo, "tree": tree,
            "bytes": facts["bytes"]}


def remove(check: Result) -> Result:
    """`git worktree remove` (no --force); a missing folder is left for prune."""
    tree = check["tree"]
    if tree["prunable"]:
        return {"done": True, "message": "folder already gone; pruned below", "freed": 0}
    code, message = run_err(["git", "worktree", "remove", tree["path"]], cwd=check["repo"], timeout=900)
    if code == 0:
        return {"done": True, "message": f"removed; branch {tree['branch'] or '(detached)'} kept",
                "freed": check["bytes"] or 0}
    return {"done": False, "message": "git kept it: " + (message.splitlines() or ["?"])[-1], "freed": 0}


def one(item: Dict, apply: bool, report: Callable[[Dict, Result], None]) -> Result:
    check = verify(item)
    result = {"id": item["id"], "kind": "worktree", "ok": check["ok"], "why": check["why"],
              "bytes": check.get("bytes"), "freed": 0, "done": False, "repo": check.get("repo")}
    if check["ok"]:
        tree = check["tree"]
        result["plan"] = "git worktree prune" if tree["prunable"] else f"git worktree remove {tree['path']}"
    if check["ok"] and apply:
        result.update(remove(check))
    report(item, result)
    return result


def clean(items: List[Dict], apply: bool, report: Callable[[Dict, Result], None], workers: int = 4) -> List[Result]:
    """Verify and remove in parallel (bounded), then prune each touched repository once."""
    results = parallel(lambda item: one(item, apply, report), items, workers)
    for repo in sorted({r["repo"] for r in results if r["done"] and r.get("repo")}):
        run_err(["git", "worktree", "prune"], cwd=repo, timeout=120)
    return results
