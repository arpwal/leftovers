"""Where the whole disk goes, split by who owns it. Read-only, no admin rights.

On a shared Mac most used space can sit in other accounts' private home
folders, which a normal user cannot read. Rather than guess, this reports:

  you           your home folder (measured by topdirs)
  other people  each other account: measured if readable, else "private"
  apps          /Applications
  shared        /Library, /opt, /usr/local, and the per-account temp
                folders in /private/var/folders (split by owner)
  macOS         the system volumes (System, Preboot, Recovery, VM)
  can't read    what is left: mostly private accounts and protected folders

Sizes of folders du could only partly read are minimums ("+").
"""
from __future__ import annotations

import os
import plistlib
import pwd
from typing import Dict, List, Optional

from common import du_bytes, human, parallel, run

USERS_DIR = "/Users"
NOT_PEOPLE = {"Shared", "Guest", ".localized"}
SHARED_DIRS = ["/Library", "/opt", "/usr/local"]
APPS_DIR = "/Applications"
VAR_FOLDERS = "/private/var/folders"
SYSTEM_ROLES = {"System", "Preboot", "Recovery", "VM", "Update"}


def owner_name(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def readable(path: str) -> bool:
    return os.access(path, os.R_OK | os.X_OK)


def measure(path: str, budget: float) -> Dict:
    size, complete = du_bytes(path, timeout=budget) if readable(path) else (None, False)
    return {"path": path, "bytes": size, "complete": complete, "private": not readable(path)}


def accounts(budget: float) -> List[Dict]:
    """Every other account's home folder: its size, or that it is private."""
    me = os.path.realpath(os.path.expanduser("~"))
    homes = []
    for entry in os.scandir(USERS_DIR):
        if entry.name in NOT_PEOPLE or not entry.is_dir(follow_symlinks=False):
            continue
        if os.path.realpath(entry.path) != me:
            homes.append(entry.path)
    rows = parallel(lambda h: measure(h, budget), homes, workers=8)
    for row in rows:
        row["user"] = owner_name(os.lstat(row["path"]).st_uid)
    return sorted(rows, key=lambda r: (r["private"], -(r["bytes"] or 0)))


def temp_by_owner(budget: float) -> Dict[str, Dict]:
    """/private/var/folders/xx/<id>/ belongs to one account each; sum by owner."""
    folders = []
    for bucket in (os.scandir(VAR_FOLDERS) if readable(VAR_FOLDERS) else []):
        if bucket.is_dir(follow_symlinks=False) and readable(bucket.path):
            folders += [e.path for e in os.scandir(bucket.path) if e.is_dir(follow_symlinks=False)]
    owners: Dict[str, Dict] = {}
    for row in parallel(lambda f: dict(measure(f, budget), owner=owner_name(os.lstat(f).st_uid)), folders, 8):
        slot = owners.setdefault(row["owner"], {"bytes": 0, "complete": True})
        slot["bytes"] += row["bytes"] or 0
        slot["complete"] = slot["complete"] and row["complete"]
    return owners


def volumes() -> List[Dict]:
    """APFS volumes on the boot container, from `diskutil apfs list -plist`."""
    code, out = run(["diskutil", "apfs", "list", "-plist"], timeout=30)
    if code != 0 or not out:
        return []
    try:
        data = plistlib.loads(out.encode())
    except Exception:  # noqa: BLE001 — diskutil output we can't parse -> no volume rows
        return []
    rows = []
    for container in data.get("Containers", []):
        for vol in container.get("Volumes", []):
            rows.append({"name": vol.get("Name", "?"), "roles": vol.get("Roles", []),
                         "bytes": vol.get("CapacityInUse", 0), "container": container.get("ContainerReference")})
    return rows


def scan(home_bytes: int, data_used: int, budget: float = 60) -> Dict:
    """Everything above, plus what is left unexplained."""
    me = owner_name(os.getuid())
    others = accounts(budget)
    apps, *shared = parallel(lambda p: measure(p, budget), [APPS_DIR] + SHARED_DIRS, workers=4)
    temp = temp_by_owner(budget)
    mine_temp = temp.pop(me, {"bytes": 0, "complete": True})
    root_container = next((v["container"] for v in volumes() if "Data" in v["roles"]), None)
    system = [v for v in volumes() if v["container"] == root_container and set(v["roles"]) & SYSTEM_ROLES]
    measured = (home_bytes + mine_temp["bytes"] + sum(r["bytes"] or 0 for r in others)
                + (apps["bytes"] or 0) + sum(r["bytes"] or 0 for r in shared)
                + sum(t["bytes"] for t in temp.values()))
    return {"me": me, "home_bytes": home_bytes, "my_temp": mine_temp, "others": others,
            "apps": apps, "shared": shared, "temp_others": temp, "system": system,
            "unexplained": max(0, data_used - measured),
            "private_count": sum(1 for r in others if r["private"])}


def plus(row: Dict) -> str:
    return human(row["bytes"]) + ("" if row.get("complete", True) else "+")


def text(s: Dict) -> str:
    people = [r for r in s["others"] if not r["private"]]
    private = [r["user"] for r in s["others"] if r["private"]]
    lines = [f"  {'You (' + s['me'] + ')':<24}{human(s['home_bytes']):>10}  home folder"
             f" + {plus(s['my_temp'])} temp files"]
    for r in people:
        lines.append(f"  {'Account ' + r['user']:<24}{plus(r):>10}  {r['path']}")
    if private:
        names = ", ".join(private[:4]) + (f" and {len(private) - 4} more" if len(private) > 4 else "")
        lines.append(f"  {f'{len(private)} private accounts':<24}{'?':>10}  {names} (can't be read without admin)")
    for owner, t in sorted(s["temp_others"].items(), key=lambda kv: -kv[1]["bytes"])[:5]:
        lines.append(f"  {'Temp of ' + owner:<24}{plus(t):>10}  in /private/var/folders")
    lines.append(f"  {'Apps':<24}{plus(s['apps']):>10}  /Applications")
    for r in s["shared"]:
        lines.append(f"  {'Shared':<24}{plus(r):>10}  {r['path']}")
    if s["system"]:
        total = sum(v["bytes"] for v in s["system"])
        parts = ", ".join(f"{v['name'] if v['name'] else '/'.join(v['roles'])} {human(v['bytes'])}"
                          for v in s["system"])
        lines.append(f"  {'macOS':<24}{human(total):>10}  {parts}")
    if s["unexplained"]:
        where = "mostly the private accounts above" if private else "macOS-protected folders"
        lines.append(f"  {'Can’t read':<24}{human(s['unexplained']):>10}  {where}; to measure, run"
                     " `sudo du -sxh /Users/* 2>/dev/null` yourself")
    return "\n".join(lines)
