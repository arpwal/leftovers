"""Where the home folder's space goes: each top-level folder and its biggest
children, measured by `du -d 1` in parallel inside a time budget.

Read-only. A folder du couldn't finish in time is reported as "at least" the
sum of the children it did finish.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from common import HOME, human, parallel, stream_lines


def measure(folder: str, budget: float) -> Dict:
    """One `du -k -x -d 1 folder`: its total and its children's sizes."""
    lines, finished = stream_lines(["du", "-k", "-x", "-d", "1", folder], budget)
    children: List[Tuple[str, int]] = []
    total = None
    for line in lines:
        size, _, path = line.rstrip("\n").partition("\t")
        if not size.isdigit():
            continue
        if path.rstrip("/") == folder.rstrip("/"):
            total = int(size) * 1024
        else:
            children.append((path, int(size) * 1024))
    children.sort(key=lambda c: c[1], reverse=True)
    complete = finished and total is not None
    if total is None:
        total = sum(size for _, size in children)
    return {"path": folder, "bytes": total, "complete": complete,
            "children": [{"path": p, "bytes": s} for p, s in children[:8]]}


def home_children(home: Path = HOME) -> List[str]:
    """Real folders directly in the home folder (symlinks skipped)."""
    out = []
    for entry in os.scandir(home):
        try:
            if entry.is_dir(follow_symlinks=False):
                out.append(entry.path)
        except OSError:
            continue
    return out


def top_dirs(budget: float = 90, limit: Optional[int] = 20) -> List[Dict]:
    """The `limit` biggest home folders, each with its biggest children."""
    folders = home_children()
    results = parallel(lambda f: measure(f, budget), folders, workers=16)
    results.sort(key=lambda r: r["bytes"], reverse=True)
    return results if limit is None else results[:limit]


def text(rows: List[Dict], home: str = str(HOME)) -> str:
    """Indented tree: top folders, then their 3 biggest children."""
    lines = []
    for row in rows:
        mark = "" if row["complete"] else "  (at least; du ran out of time)"
        lines.append(f"  {human(row['bytes']):>9}  {row['path'].replace(home, '~')}{mark}")
        for child in row["children"][:3]:
            lines.append(f"  {'':>9}    {human(child['bytes']):>9}  {child['path'].replace(home, '~')}")
    return "\n".join(lines) or "  (nothing measured)"
