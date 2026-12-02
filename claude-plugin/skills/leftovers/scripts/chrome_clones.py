"""Old copies Google Chrome leaves in the user's temp area.

Chrome copies its own app into
  $(getconf DARWIN_USER_TEMP_DIR)/../X/com.google.Chrome.code_sign_clone/code_sign_clone.XXXXXX
on update/relaunch and often never deletes the old ones (~2 GB each; one Mac
here had 55 of them). The newest copy can belong to the running Chrome, so it
is always kept; the rest are one plan item, `chrome-clones:old`.

APFS clones share blocks with the app, so du overstates what deleting frees.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional

import fsops
from common import SAFE, du_many, run
from proc_table import snapshot

ITEM_ID = "chrome-clones:old"
FOLDER = "com.google.Chrome.code_sign_clone"
PREFIX = "code_sign_clone."


def root() -> Optional[str]:
    """This user's .../X/com.google.Chrome.code_sign_clone, real path, or None."""
    code, out = run(["getconf", "DARWIN_USER_TEMP_DIR"], timeout=5)
    if code != 0 or not out.strip():
        return None
    path = os.path.realpath(os.path.join(os.path.dirname(out.strip().rstrip("/")), "X", FOLDER))
    return path if os.path.isdir(path) and fsops.plain_real_path(path) and fsops.owned_by_me(path) else None


def old_copies() -> List[str]:
    """Every copy except the newest and any a running process uses, oldest first."""
    base = root()
    if not base:
        return []
    copies = [e.path for e in os.scandir(base)
              if e.name.startswith(PREFIX) and e.is_dir(follow_symlinks=False)]
    copies.sort(key=lambda p: os.lstat(p).st_mtime)
    running = " ".join(p.args for p in snapshot(with_cwd=False).values())
    return [p for p in copies[:-1]
            if fsops.plain_real_path(p) and fsops.owned_by_me(p) and p + "/" not in running]


def items(budget: float = 120) -> List[Dict]:
    olds = old_copies()
    if not olds:
        return []
    sizes = du_many(olds, timeout=budget)
    total = sum(s or 0 for s, _ in sizes.values())
    complete = all(c for _, c in sizes.values())
    return [{"id": ITEM_ID, "label": f"{len(olds)} old Chrome copies (newest kept)", "bytes": total,
             "group": SAFE, "reason": "Known Chrome bug; APFS clones, so real gain can be smaller",
             "risk": "", "how": f"remove {len(olds)} folders in {root()}", "complete": complete}]


def check(item: Dict) -> Dict:
    """Re-list right now (the newest is re-picked and kept), then remove the rest."""
    if item["id"] != ITEM_ID:
        return {"ok": False, "why": "unknown Chrome item"}
    olds = old_copies()
    if not olds:
        return {"ok": False, "why": "no old Chrome copies left"}
    before = sum(s or 0 for s, _ in du_many(olds, timeout=300).values())

    def act() -> Dict:
        errors = [e for e in (fsops.remove_tree(p) for p in olds) if e]
        return {"done": not errors, "freed": before if not errors else 0,
                "message": f"removed {len(olds) - len(errors)} of {len(olds)}" + (f"; {errors[0]}" if errors else "")}
    return {"ok": True, "why": "", "plan": f"remove {len(olds)} old copies in {root()}", "bytes": before, "act": act}
