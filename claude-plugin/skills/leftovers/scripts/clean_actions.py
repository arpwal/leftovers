"""Verify-then-act for every non-worktree plan item. Each `check_*` re-reads
the current state and returns what it would do; `act` does it. Nothing here
runs unless clean.py was given --yes.
"""
from __future__ import annotations

import os
import re
import signal
from pathlib import Path
from typing import Callable, Dict, List, Optional

import chrome_clones
import disk_extras
import fsops
import proc_rules
from catalog import BY_ID
from common import REVIEW, SAFE, du_bytes, du_many, run_err, which
from disk_scan import cache_group
from proc_table import snapshot, still_same

DOCKER = {"docker:build-cache": (SAFE, ["docker", "builder", "prune", "-f"]),
          "docker:dangling-images": (REVIEW, ["docker", "image", "prune", "-f"]),
          "docker:stopped-containers": (REVIEW, ["docker", "container", "prune", "-f"])}


def allowed(group: str, item: Dict) -> bool:
    return group == SAFE or (group == REVIEW and bool(item.get("review_ok")))


def refuse(why: str) -> Dict:
    return {"ok": False, "why": why}


def sized(paths: List[str]) -> int:
    return sum(s or 0 for s, _ in du_many(paths, timeout=300).values())


def check_cache(item: Dict) -> Dict:
    entry = BY_ID.get(item["id"].split(":", 1)[1])
    if not entry or entry.report_only:
        return refuse("not a cleanable catalog entry")
    paths = entry.abs_paths()
    problems = [f"{p}: {why}" for p in paths for why in [fsops.check_catalog_path(p)] if why]
    if problems:
        return refuse("; ".join(problems))
    group, why = cache_group(entry, snapshot())
    if not allowed(group, item):
        return refuse(f"now {group}: {why}")
    tool = entry.clean if entry.clean and which(entry.clean[0]) else None
    if not tool and not entry.rm_ok:
        return refuse(f"needs `{entry.clean[0]}`")
    plan = " ".join(tool) if tool else "empty " + ", ".join(paths)
    before = sized(paths)

    def act() -> Dict:
        code, message = run_err(list(tool)) if tool else (1, "")
        if code != 0 and entry.rm_ok:
            failed = sum(fsops.empty_folder(p)[1] for p in paths)
            message = f"emptied by hand ({failed} entries could not be removed)" if failed else "emptied"
            code = 0
        return {"done": code == 0, "message": message.splitlines()[-1] if message else "done",
                "freed": max(0, before - sized(paths))}
    return {"ok": True, "why": why, "plan": plan, "bytes": before, "act": act}


def check_folder(item: Dict, checker: Callable[[str], Optional[str]], group_of: Callable[[str], tuple],
                 whole: bool) -> Dict:
    """claude-tmp (remove the folder) and libcache (empty it): path rules, then group rules."""
    path = item["id"].split(":", 1)[1]
    why = checker(path) or (None if fsops.owned_by_me(path) else "another account's folder")
    if why:
        return refuse(why)
    if not os.path.isdir(path):
        return refuse("already gone")
    group, reason = group_of(path)
    if not allowed(group, item):
        return refuse(f"now {group}: {reason}")
    before = du_bytes(path, timeout=300)[0] or 0

    def act() -> Dict:
        if whole:
            error = fsops.remove_tree(path)
        else:
            error = "some entries could not be removed" if fsops.empty_folder(path)[1] else None
        after = 0 if whole and not error else (du_bytes(path, 300)[0] or 0)
        return {"done": error is None, "message": error or "removed", "freed": max(0, before - after)}
    return {"ok": True, "why": reason, "plan": ("remove " if whole else "empty ") + path, "bytes": before, "act": act}


def libcache_group(path: str) -> tuple:
    """REVIEW, unless an app whose name matches the cache is running."""
    token = Path(path).name.split(".")[-1].lower()
    for proc in snapshot(with_cwd=False).values():
        if ".app/" in proc.args and len(token) > 2 and token in proc.args.lower():
            return "KEEP", f"{proc.name} ({proc.pid}) may be using it; quit it first"
    return REVIEW, "An app's cache"


def check_command(item: Dict) -> Dict:
    """docker:* and sim:unavailable: the tool's own command."""
    if item["id"] == "sim:unavailable":
        found = disk_extras.simulator_items()
        group, args = SAFE, ["xcrun", "simctl", "delete", "unavailable"]
        before = found[0]["bytes"] if found else 0
        if not found:
            return refuse("no unavailable simulators left")
    elif item["id"] in DOCKER:
        group, args = DOCKER[item["id"]]
        before = next((i["bytes"] for i in disk_extras.docker_items() if i["id"] == item["id"]), 0)
    else:
        return refuse("unknown or never-cleaned item (Docker volumes are never removed)")
    if not allowed(group, item):
        return refuse(f"{group} needs review_ok in the plan")
    if not which(args[0]):
        return refuse(f"`{args[0]}` not found")

    def act() -> Dict:
        code, message = run_err(args, timeout=1800)
        freed = re.search(r"Total reclaimed space:\s*(\S+)", message)
        amount = disk_extras.parse_docker_size(freed.group(1)) if freed else before
        return {"done": code == 0, "message": (message.splitlines() or ["done"])[-1], "freed": amount if code == 0 else 0}
    return {"ok": True, "why": "", "plan": " ".join(args), "bytes": before, "act": act}


def check_proc(item: Dict) -> Dict:
    """proc:<pid>@<start>: same process, still a leftover, ours. SIGTERM only."""
    match = re.match(r"proc:(\d+)@(\d+)$", item["id"])
    if not match:
        return refuse("bad process id")
    pid, started = int(match.group(1)), int(match.group(2))
    if not still_same(pid, started):
        return refuse("already gone (or the pid now belongs to another process)")
    procs = snapshot()
    decided = proc_rules.verdict(procs[pid], procs, proc_rules.launchd_pids()) if pid in procs else None
    if not decided or not allowed(decided[0], item):
        return refuse("no longer looks like a leftover" if not decided else f"now {decided[0]}: {decided[1]}")

    def act() -> Dict:
        os.kill(pid, signal.SIGTERM)
        return {"done": True, "message": "sent SIGTERM", "freed": 0, "freed_ram": procs[pid].rss}
    return {"ok": True, "why": decided[1], "plan": f"kill -TERM {pid} ({procs[pid].name})", "bytes": 0, "act": act}


def check_postgres(item: Dict) -> Dict:
    """pg:<datadir> in a temp folder: `pg_ctl stop -m fast`, then delete the data folder."""
    data = item["id"].split(":", 1)[1]
    real = os.path.realpath(data)
    if (not fsops.plain_real_path(real) or not real.startswith(proc_rules.TMP_PREFIXES)
            or not os.path.isfile(os.path.join(real, "PG_VERSION"))):
        return refuse("not a Postgres data folder in a temp folder (no `..` or links)")
    if not fsops.owned_by_me(real):
        return refuse("another account's database")
    data = real
    if not item.get("review_ok"):
        return refuse("REVIEW item: needs review_ok in the plan")
    postmaster = next((p for p in snapshot(with_cwd=False).values() if proc_rules.postgres_data_dir(p) == data), None)
    pg_ctl = (os.path.join(os.path.dirname(postmaster.args.split()[0]), "pg_ctl") if postmaster else None)
    pg_ctl = pg_ctl if pg_ctl and os.path.exists(pg_ctl) else which("pg_ctl")
    if postmaster and not pg_ctl:
        return refuse("pg_ctl not found to stop it first")
    before = du_bytes(data, 300)[0] or 0

    def act() -> Dict:
        if postmaster:
            code, message = run_err([pg_ctl, "-D", data, "stop", "-m", "fast", "-w"], timeout=120)
            if code != 0:
                return {"done": False, "message": "pg_ctl stop failed: " + message[-200:], "freed": 0}
        error = fsops.remove_tree(data)
        return {"done": error is None, "message": error or "stopped and removed", "freed": 0 if error else before}
    return {"ok": True, "why": "test cluster", "plan": f"pg_ctl -D {data} stop -m fast; remove {data}",
            "bytes": before, "act": act}


def check(item: Dict) -> Dict:
    kind = item["id"].split(":", 1)[0]
    if kind == "cache":
        return check_cache(item)
    if kind == "claude-tmp":
        return check_folder(item, fsops.check_claude_tmp,
                            lambda p: disk_extras.claude_tmp_group(p, snapshot()), whole=True)
    if kind == "libcache":
        return check_folder(item, fsops.check_library_cache, libcache_group, whole=False)
    if kind in ("docker", "sim"):
        return check_command(item)
    if kind == "proc":
        return check_proc(item)
    if kind == "pg":
        return check_postgres(item)
    if kind == "chrome-clones":
        return chrome_clones.check(item)
    return refuse(f"unknown item kind '{kind}'")
