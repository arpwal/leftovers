"""Disk users outside the fixed catalog: Docker, simulators, Time Machine
snapshots, Claude Code temp folders and the biggest ~/Library/Caches children.

Every function here only reads. Each returns a list of item dicts with
id, label, bytes, group, reason, risk and (if cleanable) how.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from catalog import CATALOG
from common import HOME, KEEP, REVIEW, SAFE, age_days, du_many, run, which
from proc_table import Proc, users_of

UNITS = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}
LIB_CACHES = HOME / "Library/Caches"
CATALOGUED = {Path(p).parts[2] for e in CATALOG for p in e.paths if p.startswith("Library/Caches/")}
NEVER_LIB = {"pypoetry", "CloudKit"}
CLAUDE_TMP = Path(f"/private/tmp/claude-{os.getuid()}")


def item(id_: str, label: str, size: Optional[int], group: str, reason: str, risk: str = "",
         how: str = "", complete: bool = True) -> Dict:
    return {"id": id_, "label": label, "bytes": size, "group": group, "reason": reason,
            "risk": risk, "how": how, "complete": complete}


def parse_docker_size(text: str) -> int:
    """'1.234GB' / '512MB' / '12.3kB' / '0B' -> bytes."""
    match = re.match(r"([\d.]+)\s*([kKMGT]?B)", text.strip())
    return int(float(match.group(1)) * UNITS[match.group(2).upper()]) if match else 0


def docker_items() -> List[Dict]:
    """`docker system df`: build cache is SAFE, dangling images REVIEW, volumes KEEP."""
    if not which("docker"):
        return []
    code, out = run(["docker", "system", "df", "--format", "{{json .}}"], timeout=20)
    if code != 0:
        return [item("docker:info", "Docker", None, KEEP, "Docker isn't running; start it to measure.")]
    rows = {r["Type"]: r for r in (json.loads(l) for l in out.splitlines() if l.strip().startswith("{"))}
    plan = [("Build Cache", "docker:build-cache", SAFE, "docker builder prune -f", "Rebuilt on the next build."),
            ("Images", "docker:dangling-images", REVIEW, "docker image prune -f",
             "Only untagged (dangling) images; tagged images stay."),
            ("Containers", "docker:stopped-containers", REVIEW, "docker container prune -f",
             "Stopped containers are deleted with their writable layer."),
            ("Local Volumes", "docker:volumes", KEEP, "", "Volumes can hold databases: never offered.")]
    items = []
    for kind, id_, group, how, risk in plan:
        row = rows.get(kind)
        if not row:
            continue
        reclaim = parse_docker_size(row.get("Reclaimable", "0B").split(" ")[0])
        if reclaim or group == KEEP:
            items.append(item(id_, f"Docker {kind.lower()}", reclaim if group != KEEP else parse_docker_size(row["Size"]),
                              group, f"{row.get('TotalCount', '?')} total, {row.get('Active', '?')} active", risk, how))
    return items


def simulator_items() -> List[Dict]:
    """Simulators whose runtime is gone: `xcrun simctl delete unavailable`."""
    if not which("xcrun"):
        return []
    code, out = run(["xcrun", "simctl", "list", "devices", "unavailable", "-j"], timeout=30)
    if code != 0:
        return []
    devices = [d for group in json.loads(out).get("devices", {}).values() for d in group]
    folders = [str(Path(d["dataPath"]).parent) for d in devices if d.get("dataPath")]
    if not folders:
        return []
    sizes = du_many(folders, timeout=60)
    total = sum(s or 0 for s, _ in sizes.values())
    return [item("sim:unavailable", f"{len(folders)} simulators that can't start (runtime gone)", total, SAFE,
                 "Their iOS version is no longer installed.", "They could never start again.",
                 "xcrun simctl delete unavailable")]


def snapshot_items() -> List[Dict]:
    """Local Time Machine snapshots: reported, never removed by script."""
    code, out = run(["tmutil", "listlocalsnapshots", "/"], timeout=20)
    snaps = [l for l in out.splitlines() if "com.apple" in l] if code == 0 else []
    if not snaps:
        return []
    return [item("tm:snapshots", f"{len(snaps)} local Time Machine snapshots", None, KEEP,
                 "They keep deleted files' space until macOS thins them (usually within 24 h).",
                 "macOS frees them by itself when space runs low. To remove one by hand: "
                 "`sudo tmutil deletelocalsnapshots <date>` (the user runs it, not Claude).")]


def newest_mtime_deep(path: str, depth: int = 2) -> Optional[float]:
    """Newest mtime within `depth` levels (folder mtimes don't bubble up)."""
    newest = None
    base = path.rstrip("/").count("/")
    for root, dirs, files in os.walk(path):
        if root.count("/") - base >= depth:
            dirs[:] = []
        for name in [root] + [os.path.join(root, f) for f in files + dirs]:
            try:
                mtime = os.lstat(name).st_mtime
                newest = mtime if newest is None else max(newest, mtime)
            except OSError:
                continue
    return newest


def claude_tmp_group(path: str, procs: Dict[int, Proc]) -> Tuple[str, str]:
    """KEEP this session, busy or fresh folders; REVIEW 1-3 days idle; else SAFE."""
    if Path(path).name == os.environ.get("CLAUDE_CODE_SESSION_ID", "-"):
        return KEEP, "This Claude Code session"
    users = users_of(path, procs)
    if users:
        return KEEP, "In use by " + ", ".join(users[:3])
    days = age_days(newest_mtime_deep(path))
    if days is None or days < 1:
        return KEEP, "Touched in the last day"
    return (REVIEW if days < 3 else SAFE), f"Idle {days:.0f} days"


def claude_session_dirs(root: Path = CLAUDE_TMP) -> List[str]:
    if not root.is_dir():
        return []
    return [str(s) for p in root.iterdir() if p.is_dir() and not p.is_symlink()
            for s in p.iterdir() if s.is_dir() and not s.is_symlink()]


def claude_tmp_items(procs: Dict[int, Proc]) -> List[Dict]:
    """Per-session temp folders under /private/tmp/claude-<uid>/<project>/<session>."""
    dirs = claude_session_dirs()
    sizes = du_many(dirs, timeout=30, workers=12)
    items = []
    for path in dirs:
        group, reason = claude_tmp_group(path, procs)
        size, complete = sizes[path]
        label = f"Claude temp {Path(path).parent.name[-28:]}/{Path(path).name[:8]}"
        items.append(item(f"claude-tmp:{path}", label, size, group, reason,
                          "Scratch files of a finished Claude Code session.", "rm -rf <folder>", complete))
    return items


def library_cache_items(limit: int = 12, min_bytes: int = 100 << 20) -> List[Dict]:
    """The biggest ~/Library/Caches children that the catalog doesn't already cover."""
    if not LIB_CACHES.is_dir():
        return []
    try:
        children = [str(c) for c in LIB_CACHES.iterdir() if c.is_dir() and not c.is_symlink()
                    and c.name not in CATALOGUED and c.name not in NEVER_LIB]
    except PermissionError:
        return []
    sizes = du_many(children, timeout=20, workers=12)
    biggest = sorted(children, key=lambda c: sizes[c][0] or 0, reverse=True)[:limit]
    items = []
    for path in biggest:
        size, complete = sizes[path]
        if (size or 0) < min_bytes:
            continue
        apple = Path(path).name.startswith("com.apple.")
        items.append(item(f"libcache:{path}", f"App cache {Path(path).name}", size, KEEP if apple else REVIEW,
                          "macOS-owned cache: leave it to macOS." if apple else "An app's cache; it rebuilds it.",
                          "Quit the app first; it may be slower on its next start.", "empty the folder", complete))
    return items
