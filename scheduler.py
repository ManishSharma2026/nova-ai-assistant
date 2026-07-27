"""
scheduler.py — Nova starts the conversation.

This is the one capability an always-on Dell gives you that a MacBook cannot:
Nova reaching out rather than only answering. A 7am brief is worthless on a
laptop that is shut at 7am.

Three jobs by default:

    07:00  morning brief   what today looks like, what needs deciding
    21:00  evening review  what slipped, what tomorrow holds
    12:00  sweep           stale tasks, memory needing confirmation

Design notes worth keeping:

  · Data is gathered deterministically, then the model writes it up. If the
    model is unreachable the brief still arrives, just plainer — a briefing
    that vanishes because an API was down is worse than a blunt one.

  · Last-run is persisted, so restarting the Dell at 07:30 does not re-fire
    the morning brief, and a machine that was off does not replay a backlog.

  · Briefs are stored, not pushed. They wait in the app.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import action_queue
import memory
import nova_tools

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BRIEFS_FILE = os.getenv("NOVA_BRIEFS_FILE", os.path.join(BASE_DIR, "nova_briefs.json"))
LOCAL_TZ = ZoneInfo(os.getenv("NOVA_TIMEZONE", "America/Los_Angeles"))

MORNING = os.getenv("NOVA_MORNING", "07:00")
EVENING = os.getenv("NOVA_EVENING", "21:00")
SWEEP = os.getenv("NOVA_SWEEP", "12:00")

MAX_BRIEFS = 60


# ── storage ───────────────────────────────────────────────────────────────

def _load() -> dict:
    if not os.path.exists(BRIEFS_FILE):
        return {"briefs": [], "last_run": {}}
    try:
        with open(BRIEFS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("briefs", [])
        d.setdefault("last_run", {})
        return d
    except Exception:
        return {"briefs": [], "last_run": {}}


def _save(d: dict) -> None:
    tmp = BRIEFS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
    os.replace(tmp, BRIEFS_FILE)


def add_brief(kind: str, text: str) -> dict:
    d = _load()
    b = {
        "id": uuid.uuid4().hex[:12],
        "kind": kind,
        "text": text,
        "at": datetime.now(LOCAL_TZ).isoformat(timespec="seconds"),
        "read": False,
    }
    d["briefs"].append(b)
    d["briefs"] = d["briefs"][-MAX_BRIEFS:]
    _save(d)
    print(f"   📋 {kind} brief ready")
    return b


def briefs(unread_only: bool = False) -> list[dict]:
    items = _load()["briefs"]
    if unread_only:
        items = [b for b in items if not b.get("read")]
    return list(reversed(items))


def mark_read(brief_id: str = "") -> int:
    d = _load()
    n = 0
    for b in d["briefs"]:
        if not b.get("read") and (not brief_id or b["id"] == brief_id):
            b["read"] = True
            n += 1
    if n:
        _save(d)
    return n


# ── gathering (deterministic) ─────────────────────────────────────────────

def _calendar(day: str) -> str:
    try:
        from calendar_service import format_events_for_speech, list_events_for_day

        return format_events_for_speech(list_events_for_day(day), day)
    except Exception:
        return "Calendar unavailable."


def gather(kind: str) -> dict:
    tasks = nova_tools._load_tasks()
    open_tasks = [t for t in tasks if not t["done"]]

    facts = {
        "when": datetime.now(LOCAL_TZ).strftime("%A, %B %-d"),
        "open_tasks": [t["title"] + (f" (due {t['due']})" if t.get("due") else "")
                       for t in open_tasks],
        "pending_memory": [f"{p['key']}: {p.get('old')} -> {p['value']}"
                           for p in memory.pending()],
        "queued_actions": [f"{a['tool']} {a['args']}" for a in action_queue.pending()],
    }

    if kind == "evening":
        facts["calendar_tomorrow"] = _calendar("tomorrow")
        done_today = [t["title"] for t in tasks if t.get("done")]
        facts["completed"] = done_today[-5:]
    else:
        facts["calendar_today"] = _calendar("today")

    return facts


def _plain(kind: str, f: dict) -> str:
    """Fallback write-up if the model is unavailable. Never pretty, always arrives."""
    lines = [f"{kind.title()} — {f['when']}"]
    if f.get("calendar_today"):
        lines.append(f"Calendar: {f['calendar_today']}")
    if f.get("calendar_tomorrow"):
        lines.append(f"Tomorrow: {f['calendar_tomorrow']}")
    if f.get("completed"):
        lines.append("Done: " + ", ".join(f["completed"]))
    if f["open_tasks"]:
        lines.append("Open: " + "; ".join(f["open_tasks"]))
    else:
        lines.append("Nothing open.")
    if f["pending_memory"]:
        lines.append(f"{len(f['pending_memory'])} memory update(s) awaiting confirmation.")
    if f["queued_actions"]:
        lines.append(f"{len(f['queued_actions'])} action(s) waiting for your Mac.")
    return "\n".join(lines)


PROMPTS = {
    "morning": (
        "Write my morning brief. Lead with the single thing that most needs a "
        "decision today, then the schedule, then anything overdue. Two or three "
        "short sentences. No greeting, no bullet points, no filler."
    ),
    "evening": (
        "Write my evening review. What did not get done, what tomorrow looks "
        "like, and one specific thing worth preparing tonight. Two or three "
        "short sentences. No greeting, no filler."
    ),
    "sweep": (
        "Flag only what genuinely needs my attention: anything overdue, stale, "
        "or waiting on me. If nothing does, say so in one sentence."
    ),
}


def run_job(kind: str, brain=None) -> dict:
    facts = gather(kind)
    text = _plain(kind, facts)

    if brain is not None:
        try:
            prompt = (
                f"{PROMPTS[kind]}\n\nHere is today's data as JSON. Use only "
                f"this; do not invent anything.\n{json.dumps(facts, indent=2)}"
            )
            written = brain.ask(prompt)
            if written and len(written) > 15:
                text = written
        except Exception as e:
            print(f"   ⚠️  brief write-up failed ({e}); using plain version")

    return add_brief(kind, text)


# ── the loop ──────────────────────────────────────────────────────────────

def _due(name: str, hhmm: str, last: dict) -> bool:
    now = datetime.now(LOCAL_TZ)
    try:
        h, m = (int(x) for x in hhmm.split(":"))
    except Exception:
        return False

    scheduled = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if now < scheduled:
        return False

    # Only if we have not already run it today. This is what stops a reboot
    # at 07:30 from re-firing the morning brief, and stops a machine that was
    # off for two days from dumping a backlog when it comes back.
    ran = last.get(name)
    if ran:
        try:
            if datetime.fromisoformat(ran).date() == now.date():
                return False
        except Exception:
            pass

    # and not so late it is pointless
    return now - scheduled < timedelta(hours=4)


def tick(brain=None) -> list[str]:
    d = _load()
    last = d["last_run"]
    fired = []

    for name, at in (("morning", MORNING), ("evening", EVENING), ("sweep", SWEEP)):
        if _due(name, at, last):
            run_job(name, brain)
            d = _load()                    # run_job rewrote the file
            d["last_run"][name] = datetime.now(LOCAL_TZ).isoformat(timespec="seconds")
            _save(d)
            last = d["last_run"]
            fired.append(name)

    return fired


def start(brain=None, interval: float = 60.0) -> threading.Thread:
    def loop():
        print(f"   ⏰ scheduler on — morning {MORNING}, evening {EVENING}, sweep {SWEEP}")
        while True:
            try:
                tick(brain)
            except Exception as e:
                print(f"   ⚠️  scheduler: {e}")
            time.sleep(interval)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] in PROMPTS:
        kind = sys.argv[1]
        print(f"Running '{kind}' now...\n")
        try:
            from brain import Brain

            b = Brain()
        except Exception:
            b = None
        print(run_job(kind, b)["text"])
    else:
        print("Recent briefs:\n")
        for b in briefs()[:5]:
            flag = " " if b["read"] else "•"
            print(f"{flag} [{b['kind']}] {b['at']}\n  {b['text']}\n")
        print("Run one now:  python scheduler.py morning|evening|sweep")
