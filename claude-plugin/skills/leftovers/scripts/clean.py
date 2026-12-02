#!/usr/bin/env python3
"""Clears exactly the items in a plan, after re-checking each one.

  clean.py --plan plan.json            dry run: says what it would do, changes nothing
  clean.py --plan plan.json --yes      does it
  clean.py ... [--json] [--workers N]

The plan is {"items": [{"id": "...", "review_ok": false, "repo": "..."}]},
written by make_plan.py from the scans. Every item is re-verified right
before it is touched: a worktree that gained changes, an open PR or a
running process since the scan is refused, and so is any KEEP item, any
REVIEW item without "review_ok": true, and any path outside the allowlist.
Progress lines go to stderr, so it can run in the background.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

import clean_actions  # noqa: E402
import clean_worktrees  # noqa: E402
from common import HOME, df_root, emit, human, log, parallel, table  # noqa: E402

LOCK = threading.Lock()


def load_plan(path: str) -> List[Dict]:
    data = json.loads(Path(path).read_text())
    items = data.get("items", data) if isinstance(data, dict) else data
    return [{"id": i} if isinstance(i, str) else i for i in items]


class Progress:
    def __init__(self, total: int, apply: bool):
        self.total, self.done, self.apply = total, 0, apply

    def __call__(self, item: Dict, result: Dict) -> None:
        with LOCK:
            self.done += 1
            if not result["ok"]:
                state = f"REFUSED ({result['why']})"
            elif not self.apply:
                state = f"would {result.get('plan', 'remove')} ({human(result.get('bytes'))})"
            else:
                state = ("done" if result.get("done") else "FAILED") + f": {result.get('message', '')}"
            log(f"[{self.done}/{self.total}] {item['id']}: {state}")


def run_item(item: Dict, apply: bool, report: Progress) -> Dict:
    check = clean_actions.check(item)
    result = {"id": item["id"], "kind": item["id"].split(":", 1)[0], "ok": check["ok"], "why": check["why"],
              "plan": check.get("plan"), "bytes": check.get("bytes"), "freed": 0, "done": False}
    if check["ok"] and apply:
        try:
            result.update(check["act"]())
        except OSError as error:
            result.update(done=False, message=str(error))
    report(item, result)
    return result


def run(plan: List[Dict], apply: bool, workers: int) -> Dict:
    before = df_root()
    report = Progress(len(plan), apply)
    trees = [i for i in plan if i["id"].startswith("wt:")]
    others = [i for i in plan if not i["id"].startswith("wt:")]
    results = clean_worktrees.clean(trees, apply, report, workers)
    results += parallel(lambda i: run_item(i, apply, report), others, workers=2)
    after = df_root()
    return {"applied": apply, "results": results, "df_before": before, "df_after": after,
            "freed_estimate": sum(r.get("freed") or 0 for r in results),
            "freed_df": after["free"] - before["free"]}


def short(text: str) -> str:
    text = text.replace(str(HOME), "~")
    return text if len(text) <= 70 else "..." + text[-67:]


def text(data: Dict) -> str:
    rows = []
    for r in data["results"]:
        status = ("done" if r.get("done") else "failed") if data["applied"] and r["ok"] else \
            ("ok" if r["ok"] else "refused")
        detail = (r.get("message") or r.get("plan") or "") if r["ok"] else r["why"]
        size = human(r.get("freed")) if data["applied"] else human(r.get("bytes"))
        rows.append([short(r["id"]), status, size, short(str(detail))[:90]])
    head = "Cleaned" if data["applied"] else "DRY RUN (nothing changed; add --yes to do it)"
    out = [head, table(rows, ["item", "status", "freed" if data["applied"] else "size", "detail"])]
    b, a = data["df_before"]["free"], data["df_after"]["free"]
    if data["applied"]:
        out += ["", f"Freed (sum of items): {human(data['freed_estimate'])}",
                f"Free space: {human(b)} -> {human(a)} ({'+' if a >= b else '-'}{human(abs(a - b))})",
                "APFS can take a minute to show freed space; snapshots can hold it longer."]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan", required=True, help="plan.json from make_plan.py")
    parser.add_argument("--yes", action="store_true", help="actually do it (default is a dry run)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--workers", type=int, default=4, help="worktrees removed at once")
    args = parser.parse_args()
    started = time.time()
    data = run(load_plan(args.plan), args.yes, max(1, args.workers))
    data["elapsed_s"] = round(time.time() - started, 1)
    emit(data, args.json, text)


if __name__ == "__main__":
    main()
