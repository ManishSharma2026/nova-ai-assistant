"""
action_queue.py — work that can only happen on your Mac.

Nine of Nova's twelve tools run anywhere: calendar is an API call, memory and
tasks are files. Three drive your desktop — opening apps, opening a browser —
and those are meaningless on a headless server in a corner.

So when Nova runs somewhere other than your Mac, those tools are queued
instead of executed. The Mac agent drains the queue when the lid is open.

The point is honesty. Without this, "open my tracker" from your phone either
silently does nothing or claims success while opening a window on a machine
nobody is looking at. Queued work is visible work.

Set NOVA_ROLE:
    local    running on the Mac — execute immediately  (default)
    server   running on the Dell — queue for the agent
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
QUEUE_FILE = os.getenv("NOVA_QUEUE_FILE", os.path.join(BASE_DIR, "nova_queue.json"))

ROLE = os.getenv("NOVA_ROLE", "local").lower().strip()
IS_SERVER = ROLE == "server"

STALE_AFTER_HOURS = 24      # "open Chrome" from yesterday is not worth doing


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load() -> list[dict]:
    if not os.path.exists(QUEUE_FILE):
        return []
    try:
        with open(QUEUE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    tmp = QUEUE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)
    os.replace(tmp, QUEUE_FILE)


def enqueue(tool: str, args: dict, note: str = "") -> dict:
    items = _load()
    item = {
        "id": uuid.uuid4().hex[:12],
        "tool": tool,
        "args": args or {},
        "note": note,
        "status": "pending",
        "created": _now(),
        "done_at": None,
        "result": None,
    }
    items.append(item)
    _save(items[-200:])
    return item


def pending() -> list[dict]:
    """Fresh pending actions, oldest first. Stale ones are dropped."""
    from datetime import timedelta

    cutoff = datetime.now(timezone.utc) - timedelta(hours=STALE_AFTER_HOURS)
    out = []
    for i in _load():
        if i["status"] != "pending":
            continue
        try:
            if datetime.fromisoformat(i["created"]) < cutoff:
                continue
        except Exception:
            pass
        out.append(i)
    return out


def complete(action_id: str, result: str) -> bool:
    items = _load()
    for i in items:
        if i["id"] == action_id:
            i["status"] = "done"
            i["result"] = result
            i["done_at"] = _now()
            _save(items)
            return True
    return False


def clear_done() -> int:
    items = _load()
    keep = [i for i in items if i["status"] == "pending"]
    _save(keep)
    return len(items) - len(keep)


def summary() -> str:
    n = len(pending())
    if not n:
        return ""
    return f"{n} action{'s' if n != 1 else ''} waiting for your Mac"


if __name__ == "__main__":
    p = pending()
    print(f"role: {ROLE}  ({'queues' if IS_SERVER else 'executes'} local tools)")
    print(f"queue file: {QUEUE_FILE}")
    if not p:
        print("nothing pending")
    for i in p:
        print(f"  [{i['id']}] {i['tool']}({i['args']})  since {i['created']}")
