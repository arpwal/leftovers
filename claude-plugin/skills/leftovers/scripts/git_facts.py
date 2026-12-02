"""Read-only git facts: finding repositories, listing worktrees, status, and
whether a commit is already on the default branch (merged or squash-merged).

Ported from the Leftovers app (`Worktrees/RepoFinder.swift`,
`WorktreeScanner.swift`, `SquashMergeCheck.swift`). Every git call sets
GIT_OPTIONAL_LOCKS=0 so `git status` never rewrites an index.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from common import HOME, run

READ_ONLY = {"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
ROOTS = ["Documents", "Developer", "Projects", "code", "Code", "src", "repos", "GitHub", "Sites", "work"]
SKIP = {"node_modules", ".build", "build", "dist", "Library", "Pods", "DerivedData", "vendor", ".venv", "venv",
        ".cache", "target"}
MAX_DEPTH = 4


def git(args: List[str], cwd: str, timeout: float = 20, env: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
    return run(["git"] + args, cwd=cwd, timeout=timeout, env=dict(READ_ONLY, **(env or {})))


# ---------- finding repositories ----------

def repo_of_common_dir(common: str) -> str:
    """'/x/repo/.git' -> '/x/repo'; a bare repository is its own root."""
    common = common.rstrip("/")
    return os.path.dirname(common) if os.path.basename(common) == ".git" else common


def repo_of_gitfile(gitfile: str) -> Optional[str]:
    """A linked worktree's `.git` file names <common>/worktrees/<name>: return the repo."""
    try:
        text = Path(gitfile).read_text(errors="ignore").strip()
    except OSError:
        return None
    match = re.match(r"gitdir:\s*(.+)", text)
    if not match:
        return None
    gitdir = Path(match.group(1))
    gitdir = gitdir if gitdir.is_absolute() else (Path(gitfile).parent / gitdir).resolve()
    return repo_of_common_dir(str(gitdir.parent.parent)) if gitdir.parent.name == "worktrees" else None


def scan_folder(folder: str, depth: int, found: Set[str]) -> None:
    """Walk code folders: a `.git` folder is a repo, a `.git` file points at one."""
    if depth > MAX_DEPTH:
        return
    dotgit = os.path.join(folder, ".git")
    if os.path.isdir(dotgit):
        found.add(folder)
        return
    if os.path.isfile(dotgit):
        repo = repo_of_gitfile(dotgit)
        if repo and os.path.isdir(repo):
            found.add(repo)
        return
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith(".") or entry.name in SKIP:
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                scan_folder(entry.path, depth + 1, found)
        except OSError:
            continue


def repo_of_folder(folder: str) -> Optional[str]:
    code, out = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], folder, timeout=5)
    return repo_of_common_dir(out.strip()) if code == 0 and out.strip() else None


def find_repos(roots: Iterable[str], also: Iterable[str] = ()) -> List[str]:
    """Repos under roots, plus the repos of `also` folders (e.g. where processes work)."""
    found: Set[str] = set()
    for root in roots:
        if os.path.isdir(root):
            scan_folder(root, 0, found)
    for folder in sorted(set(also)):
        known = any(folder == r or folder.startswith(r + "/") for r in found)
        if not known and folder.startswith(str(HOME) + "/") and os.path.isdir(folder):
            repo = repo_of_folder(folder)
            if repo:
                found.add(repo)
    return sorted(found)


def default_roots() -> List[str]:
    return [str(HOME / r) for r in ROOTS]


# ---------- worktrees ----------

def list_worktrees(repo: str) -> List[Dict]:
    """`git worktree list --porcelain`; the first entry is the main checkout."""
    code, out = git(["worktree", "list", "--porcelain"], repo)
    if code != 0:
        return []
    trees = []
    for index, block in enumerate(b for b in out.strip().split("\n\n") if b.strip()):
        tree = {"path": None, "head": None, "branch": None, "is_main": index == 0, "locked": False,
                "prunable": False, "bare": False, "repo": repo}
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            if key == "worktree":
                tree["path"] = value
            elif key == "HEAD":
                tree["head"] = value
            elif key == "branch":
                tree["branch"] = value.replace("refs/heads/", "", 1)
            elif key in ("locked", "prunable", "bare"):
                tree[key] = True
        if tree["path"]:
            trees.append(tree)
    return trees


def default_refs(repo: str) -> List[str]:
    """The default branch, remote and local: 'on main' means on either."""
    code, out = git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], repo, timeout=5)
    remote = out.strip() if code == 0 else ""
    candidates = [remote, remote.split("/", 1)[-1]] if remote else ["origin/main", "main", "origin/master", "master"]
    refs = []
    for ref in candidates:
        if ref and git(["rev-parse", "--verify", "--quiet", ref + "^{commit}"], repo, timeout=5)[0] == 0:
            refs.append(ref)
    return refs


def status_counts(path: str) -> Optional[Tuple[int, int]]:
    """(tracked changes, untracked files), ignored files excluded. None if unreadable."""
    code, out = git(["status", "--porcelain=v1", "--untracked-files=normal"], path, timeout=45)
    if code != 0:
        return None
    lines = [l for l in out.splitlines() if l.strip()]
    untracked = sum(1 for l in lines if l.startswith("??"))
    return len(lines) - untracked, untracked


def is_ancestor(repo: str, commit: str, ref: str) -> bool:
    return git(["merge-base", "--is-ancestor", commit, ref], repo, timeout=20)[0] == 0


def in_default(repo: str, commit: Optional[str], refs: List[str]) -> bool:
    return bool(commit) and any(is_ancestor(repo, commit, ref) for ref in refs)


def on_some_branch(repo: str, commit: Optional[str]) -> bool:
    """Is the commit reachable from any local or remote branch? A detached
    worktree whose HEAD is on none would lose those commits when removed."""
    if not commit:
        return True
    code, out = git(["for-each-ref", "--contains", commit, "--count=1", "--format=%(refname)",
                     "refs/heads", "refs/remotes"], repo, timeout=30)
    return code != 0 or bool(out.strip())  # unreadable -> don't claim it's orphaned


def commit_time(repo: str, commit: Optional[str]) -> Optional[int]:
    code, out = git(["show", "-s", "--format=%ct", commit], repo, timeout=10) if commit else (1, "")
    return int(out.strip()) if code == 0 and out.strip().isdigit() else None


def squash_merged(repo: str, commit: str, main: str) -> bool:
    """Is the branch's whole change already on main as one squashed commit?

    Builds the change as one probe commit on its merge base, then asks
    `git cherry` (a leading '-' = main has an equivalent patch). The probe
    is written to a scratch object folder, so the repository never changes.
    """
    code, common = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], repo, timeout=5)
    if code != 0:
        return False
    scratch = tempfile.mkdtemp(prefix="leftovers-probe-")
    env = {"GIT_OBJECT_DIRECTORY": scratch, "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.path.join(common.strip(), "objects"),
           "GIT_AUTHOR_NAME": "leftovers", "GIT_AUTHOR_EMAIL": "probe@localhost",
           "GIT_COMMITTER_NAME": "leftovers", "GIT_COMMITTER_EMAIL": "probe@localhost"}
    try:
        base = git(["merge-base", main, commit], repo)[1].strip()
        tree = git(["rev-parse", commit + "^{tree}"], repo)[1].strip()
        if not base or not tree or tree == git(["rev-parse", base + "^{tree}"], repo)[1].strip():
            return False
        probe = git(["commit-tree", tree, "-p", base, "-m", "leftovers squash probe"], repo, env=env)[1].strip()
        if not probe:
            return False
        return git(["cherry", main, probe], repo, timeout=60, env=env)[1].startswith("-")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def gitdir_of(path: str) -> Optional[str]:
    """The private git folder of a worktree (holds its index and HEAD log)."""
    dotgit = os.path.join(path, ".git")
    if os.path.isdir(dotgit):
        return dotgit
    try:
        match = re.match(r"gitdir:\s*(.+)", Path(dotgit).read_text(errors="ignore").strip())
    except OSError:
        return None
    return match.group(1) if match else None


def origin_slug(repo: str) -> Optional[str]:
    """'owner/name' when origin is on github.com."""
    code, out = git(["remote", "get-url", "origin"], repo, timeout=5)
    match = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", out.strip()) if code == 0 else None
    return match.group(1) if match else None
