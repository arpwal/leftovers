"""Shared helpers for the leftovers scripts: subprocesses, sizes, output.

Python 3.9+ stdlib only. Every helper is read-only.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

HOME = Path.home()
EXTRA_PATH = ["/opt/homebrew/bin", "/usr/local/bin", str(HOME / ".local/bin"), str(HOME / ".cargo/bin"),
              str(HOME / "go/bin"), str(HOME / ".bun/bin")]
ENV = dict(os.environ, LC_ALL="C", PATH=os.pathsep.join(EXTRA_PATH + [os.environ.get("PATH", "")]))

SAFE, REVIEW, KEEP = "SAFE", "REVIEW", "KEEP"
GROUPS = (SAFE, REVIEW, KEEP)


# ---------- subprocesses ----------

def which(tool: str) -> Optional[str]:
    """Finds a tool on PATH plus the usual Homebrew/user bin folders."""
    return shutil.which(tool, path=ENV["PATH"])


def run(args: List[str], cwd: Optional[str] = None, timeout: float = 30,
        env: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
    """Runs a command; returns (exit code, stdout). 124 on timeout, 127 if missing."""
    try:
        proc = subprocess.run(args, cwd=cwd, env=dict(ENV, **(env or {})), timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        return proc.returncode, proc.stdout
    except subprocess.TimeoutExpired:
        return 124, ""
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return 127, ""


def run_err(args: List[str], cwd: Optional[str] = None, timeout: float = 600) -> Tuple[int, str]:
    """Like run(), but returns stdout+stderr: for actions whose message matters."""
    try:
        proc = subprocess.run(args, cwd=cwd, env=ENV, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return proc.returncode, proc.stdout.strip()
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {int(timeout)}s"
    except (FileNotFoundError, NotADirectoryError, PermissionError) as error:
        return 127, str(error)


def stream_lines(args: List[str], timeout: float) -> Tuple[List[str], bool]:
    """Collects stdout lines until the command ends or the deadline passes.

    Returns (lines, finished). On timeout the process is killed and the lines
    read so far are kept, so callers can show partial results.
    """
    lines: List[str] = []
    try:
        proc = subprocess.Popen(args, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except FileNotFoundError:
        return lines, True
    reader = threading.Thread(target=lambda: lines.extend(proc.stdout), daemon=True)
    reader.start()
    reader.join(timeout)
    if reader.is_alive():
        proc.kill()
        reader.join(2)
        return list(lines), False
    proc.wait()
    return lines, True


def parallel(fn: Callable[[Any], Any], items: Iterable[Any], workers: int = 8) -> List[Any]:
    """Maps fn over items on threads, keeping order."""
    items = list(items)
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(items)))) as pool:
        return list(pool.map(fn, items))


# ---------- sizes ----------

def du_bytes(path: str, timeout: float = 60) -> Tuple[Optional[int], bool]:
    """Disk use of a path in bytes, from `du -sk -x`. Returns (bytes, complete).

    A path that is missing gives (0, True); a timeout gives (None, False).
    du exits 1 when it could not read part of the tree (another account's or
    a macOS-protected folder): the size is then a minimum, so complete=False.
    """
    if not os.path.lexists(path):
        return 0, True
    code, out = run(["du", "-sk", "-x", path], timeout=timeout)
    if code == 124:
        return None, False
    first = out.strip().split("\t", 1)[0] if out.strip() else ""
    return (int(first) * 1024 if first.isdigit() else None), code == 0


def du_many(paths: Iterable[str], timeout: float = 60, workers: int = 8) -> Dict[str, Tuple[Optional[int], bool]]:
    """du_bytes for many paths in parallel."""
    paths = list(paths)
    return dict(zip(paths, parallel(lambda p: du_bytes(p, timeout), paths, workers)))


def df_root(path: str = "/") -> Dict[str, int]:
    """Total, used and free bytes of the volume holding path."""
    usage = shutil.disk_usage(path)
    return {"total": usage.total, "used": usage.used, "free": usage.free}


def human(n: Optional[float]) -> str:
    """1536 -> '1.5 KB'. None -> '?'."""
    if n is None:
        return "?"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def newest_mtime(path: str) -> Optional[float]:
    """Newest mtime of a folder and its direct children (cheap 'last touched')."""
    try:
        newest = os.lstat(path).st_mtime
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    continue
        return newest
    except OSError:
        return None


def age_days(epoch: Optional[float]) -> Optional[float]:
    return None if epoch is None else max(0.0, (time.time() - epoch) / 86400)


def is_inside(path: str, folder: str) -> bool:
    """True when path is folder or below it (string prefix on real paths)."""
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip("/") + "/")


# ---------- output ----------

def emit(data: Any, as_json: bool, text: Callable[[Any], str], save: Optional[str] = None) -> None:
    """Prints JSON for agents or text for people; `save` also writes the JSON to a file."""
    if save:
        Path(save).write_text(json.dumps(data, indent=2, sort_keys=True, default=str))
    if as_json:
        print(json.dumps(data, indent=2, sort_keys=True, default=str))
    else:
        print(text(data))


def table(rows: List[List[str]], header: List[str]) -> str:
    """A plain aligned text table."""
    if not rows:
        return "  (none)"
    widths = [max(len(str(r[i])) for r in rows + [header]) for i in range(len(header))]
    line = lambda r: "  " + "  ".join(str(c).ljust(widths[i]) for i, c in enumerate(r)).rstrip()
    return "\n".join([line(header), line(["-" * w for w in widths])] + [line(r) for r in rows])


def log(message: str) -> None:
    """Progress line on stderr, flushed at once (safe for background runs)."""
    print(message, file=sys.stderr, flush=True)
