"""Gathers every fact the judge needs about one worktree. Read-only.

`RepoContext` holds what is shared by a repository's worktrees (default
branch refs, PR map); `inspect` adds the per-worktree checks. clean.py
calls the same functions again just before it removes anything.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional

import git_facts
import pr_state
from common import age_days, du_bytes, is_inside, newest_mtime
from proc_table import Proc, users_of
from worktree_judge import judge


@dataclass
class RepoContext:
    repo: str
    refs: List[str]
    prs: Optional[Dict[str, List[Dict]]]   # None: no gh or not on GitHub -> git-only checks
    pr_error: bool = False                 # gh and GitHub exist but didn't answer -> KEEP all


def context_for(repo: str, branches: List[str], use_gh: bool = True, bulk: bool = True) -> RepoContext:
    """bulk: one list of the repo's recent PRs (scans). Else one query per branch (clean.py)."""
    slug = git_facts.origin_slug(repo) if use_gh else None
    prs = pr_state.pr_map(slug, branches) if bulk else pr_state.per_branch(slug, branches)
    pr_error = prs is None and bool(slug) and pr_state.which("gh") is not None
    return RepoContext(repo, git_facts.default_refs(repo), prs, pr_error)


def touched(path: str) -> Optional[float]:
    """Last sign of life: the folder, its direct children, its index and HEAD log."""
    stamps = [newest_mtime(path)]
    gitdir = git_facts.gitdir_of(path)
    for name in ("index", "logs/HEAD", "HEAD") if gitdir else ():
        try:
            stamps.append(os.stat(os.path.join(gitdir, name)).st_mtime)
        except OSError:
            continue
    stamps = [s for s in stamps if s]
    return max(stamps) if stamps else None


def cwd_is_inside(path: str) -> bool:
    here = [os.getcwd(), os.environ.get("PWD", "")]
    return any(h and is_inside(h, path) for h in here)


def pr_facts(tree: Dict, ctx: RepoContext) -> Dict:
    if ctx.prs is None:
        return {"prs_known": False, "pr": None, "head_in_pr": False, "pr_error": ctx.pr_error}
    pr = pr_state.summarize(ctx.prs.get(tree["branch"])) if tree.get("branch") else None
    head_in_pr = bool(pr and pr["head"] and tree.get("head")
                      and (pr["head"] == tree["head"] or git_facts.is_ancestor(ctx.repo, tree["head"], pr["head"])))
    return {"prs_known": True, "pr": pr, "head_in_pr": head_in_pr}


def landing_facts(tree: Dict, ctx: RepoContext, decided: bool) -> Dict:
    """in_main always; the slower squash probe only when nothing else decided it."""
    in_main = git_facts.in_default(ctx.repo, tree.get("head"), ctx.refs)
    squash = False
    if not in_main and not decided and tree.get("head") and ctx.refs:
        squash = git_facts.squash_merged(ctx.repo, tree["head"], ctx.refs[0])
    return {"in_main": in_main, "squash": squash}


def inspect(tree: Dict, ctx: RepoContext, procs: Dict[int, Proc], measure: bool = True) -> Dict:
    """All facts for one worktree, plus its verdict."""
    f = dict(tree, is_cwd=cwd_is_inside(tree["path"]) if not tree["prunable"] else False)
    if not tree["prunable"] and not tree["is_main"]:
        f["touched"] = touched(tree["path"])
        counts = git_facts.status_counts(tree["path"])
        f["tracked"], f["untracked"] = counts if counts else (None, None)
        f["users"] = users_of(tree["path"], procs)
        f.update(pr_facts(tree, ctx))
        open_pr = bool(f["pr"] and f["pr"]["state"] == "OPEN")
        decided = open_pr or f["head_in_pr"] or bool(f["tracked"]) or bool(f["users"])
        f.update(landing_facts(tree, ctx, decided))
        f["orphan_commits"] = (not tree.get("branch") and not f["in_main"]
                               and not git_facts.on_some_branch(ctx.repo, tree.get("head")))
        last = git_facts.commit_time(ctx.repo, tree.get("head"))
        f["last_commit"], f["last_commit_days"] = last, age_days(last)
    sized = measure and not tree["prunable"] and not tree["is_main"]
    f["bytes"], f["complete"] = du_bytes(tree["path"], timeout=180) if sized else (0, True)
    f["group"], f["reason"] = judge(f)
    f["id"] = "wt:" + tree["path"]
    return f
