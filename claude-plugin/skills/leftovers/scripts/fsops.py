"""The only code that deletes files by hand. Every call is checked against an
allowlist first; symlinks are never followed (a link is unlinked, not
entered).
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Optional, Tuple

from catalog import allowlisted
from common import HOME
from disk_extras import CATALOGUED, CLAUDE_TMP, LIB_CACHES, NEVER_LIB


def plain_real_path(path: str) -> bool:
    """Absolute, already normal (no `..`, `.`, `//`), and no symlink anywhere:
    the path is exactly its real path. `/x/claude-501/p/..` normalizes to a
    parent folder, so it must fail here rather than be checked by its parts."""
    return (os.path.isabs(path) and path == os.path.normpath(path)
            and os.path.realpath(path) == path and not os.path.islink(path))


def owned_by_me(path: str) -> bool:
    """On a shared Mac, never touch another account's files."""
    try:
        return os.lstat(path).st_uid == os.getuid()
    except OSError:
        return False


def check_catalog_path(path: str) -> Optional[str]:
    """None if path may be emptied as a catalog cache; else why not."""
    if not allowlisted(path):
        return "not a catalog path (allowlist)"
    if not path.startswith(str(HOME) + "/"):
        return "outside the home folder"
    if os.path.lexists(path) and not plain_real_path(path):
        return "is or passes through a symlink"
    return None


def check_library_cache(path: str) -> Optional[str]:
    """A direct, real child of ~/Library/Caches that the catalog doesn't own."""
    p = Path(path)
    if p.parent != LIB_CACHES or not plain_real_path(path):
        return "not a direct, real folder in ~/Library/Caches"
    if p.name in CATALOGUED or p.name in NEVER_LIB or p.name.startswith("com.apple."):
        return "this cache is owned by the catalog or by macOS"
    return None


def check_claude_tmp(path: str) -> Optional[str]:
    """/private/tmp/claude-<uid>/<project>/<session>, exactly that depth, no links."""
    p = Path(path)
    if p.parent.parent != CLAUDE_TMP or not plain_real_path(path):
        return f"not a session folder under {CLAUDE_TMP}"
    return None


def empty_folder(path: str) -> Tuple[int, int]:
    """Deletes what is inside path, keeps the folder. Returns (removed, failed)."""
    removed = failed = 0
    if not os.path.isdir(path) or os.path.islink(path):
        return 0, 0
    for entry in os.scandir(path):
        try:
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)
            removed += 1
        except OSError:
            failed += 1
    return removed, failed


def remove_tree(path: str) -> Optional[str]:
    """Removes a real folder (never through a link). None on success, else the error."""
    if os.path.islink(path) or not os.path.isdir(path):
        return "not a real folder"
    try:
        shutil.rmtree(path)
        return None
    except OSError as error:
        return str(error)
