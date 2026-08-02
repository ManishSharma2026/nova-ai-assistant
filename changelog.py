"""
changelog.py — Cass tells you what changed, and how to check it.

    ./run.sh changes

The problem this solves: things get built, you are told about them in a
conversation, and a week later you have no idea what Cass can actually do or
whether a given feature ever worked on your machine. A list of features is
not enough — half of them depend on a permission or a key that may not be in
place. So every entry carries a way to TEST it.

Entries are marked read once you have seen them, so this only ever shows you
what is new.
"""

from __future__ import annotations

import json
import os
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
SEEN_FILE = os.path.join(BASE, ".changelog_seen")

# Newest first. Keep `test` runnable and honest — if it needs a permission
# that might be missing, say so in `note`.
ENTRIES = [
    {
        "id": "2026-07-31-machine",
        "date": "2026-07-31",
        "title": "Cass can use the Mac",
        "items": [
            "Create folders, write files, run commands, open any app",
            "Delete via the Trash — recoverable, never rm",
            "Read your screen (on-device OCR, nothing transmitted)",
            "Clipboard both ways, window snapping, Do Not Disturb, wifi",
            "Play a specific YouTube video, control Spotify and Music",
        ],
        "test": [
            ('say: "make a folder called test-cass in my documents"', ""),
            ('say: "read my screen"', "needs Screen Recording permission"),
            ('say: "put vs code on the left"', "needs Accessibility permission"),
            ('say: "play lofi on youtube"', ""),
            ('say: "what did I copy"', ""),
        ],
        "note": "Run ./run.sh permissions first — macOS will not prompt for "
                "screen or window access from a terminal, so those two fail "
                "silently until you add Terminal by hand.",
    },
    {
        "id": "2026-07-31-routing",
        "date": "2026-07-31",
        "title": "Local first, cloud on demand",
        "items": [
            "qwen2.5:7b answers most things; cloud only when local fails",
            'Say "ask Gemini" or "think harder" to force the big model',
            'Say "stay local" to force the small one',
            "Escalations are recorded as training data, weighted 3x",
        ],
        "test": [
            ('say: "what\'s on my calendar" — watch for 🖥️ local in the terminal', ""),
            ('say: "ask gemini what you think of my week"', "should show ☁️"),
        ],
        "note": "",
    },
    {
        "id": "2026-07-31-google",
        "date": "2026-07-31",
        "title": "Calendar, Tasks, Contacts, Drive",
        "items": [
            "Calendar reading and event creation, with real date parsing",
            "Google Tasks — syncs to Reminders on your phone",
            "Contacts — 'text mum' resolves a real number",
            "Location to street level, feeding weather and travel times",
        ],
        "test": [
            ('say: "what\'s on my calendar"', ""),
            ('say: "put gym at 6pm tomorrow"', ""),
            ('say: "where am I"', "needs Location Services"),
            ('say: "remind me on my phone to call back"', ""),
        ],
        "note": "",
    },
]


def _seen() -> set[str]:
    try:
        with open(SEEN_FILE, encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()


def _mark(ids) -> None:
    try:
        with open(SEEN_FILE, "w", encoding="utf-8") as f:
            json.dump(sorted(set(_seen()) | set(ids)), f)
    except Exception:
        pass


def unread() -> list[dict]:
    s = _seen()
    return [e for e in ENTRIES if e["id"] not in s]


def summary_for_speech() -> str:
    """One or two sentences Cass can say out loud on startup."""
    new = unread()
    if not new:
        return ""
    if len(new) == 1:
        e = new[0]
        return f"Update: {e['title'].lower()}. Say 'what's new' for the details."
    return (f"{len(new)} updates since you last looked — "
            f"{', '.join(e['title'].lower() for e in new[:2])}"
            f"{' and more' if len(new) > 2 else ''}. Say 'what's new'.")


def show(all_entries: bool = False) -> None:
    entries = ENTRIES if all_entries else unread()
    if not entries:
        print("\n  Nothing new since you last looked.")
        print("  ./run.sh changes --all to see everything.\n")
        return

    print()
    for e in entries:
        print(f"  ── {e['title']}  ({e['date']})")
        for item in e["items"]:
            print(f"     · {item}")
        if e["test"]:
            print("\n     try it:")
            for cmd, caveat in e["test"]:
                print(f"       {cmd}" + (f"   ← {caveat}" if caveat else ""))
        if e["note"]:
            print(f"\n     note: {e['note']}")
        print()

    _mark(x["id"] for x in entries)
    print("  Marked as read.\n")


if __name__ == "__main__":
    import sys

    show(all_entries="--all" in sys.argv)
