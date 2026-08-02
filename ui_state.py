"""
ui_state.py — things Nova can switch on in the interface.

The brain runs server-side; the camera lives in the browser. So a tool cannot
start hand tracking directly — it sets a flag here, the UI polls /state, sees
it, and acts. One shared file so it survives a restart and works whether the
brain is reached from the phone or the Mac.

Deliberately tiny. This is UI intent, not application data — anything with
real meaning belongs in memory or the store.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.getenv("NOVA_UI_STATE_FILE", os.path.join(BASE_DIR, "nova_ui_state.json"))

DEFAULTS = {
    "hand_control": False,
    "view": "",          # "" | "focus" | "deep"  ("" = leave it alone)
    "ambient": False,
}


def _load() -> dict:
    d = dict(DEFAULTS)
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                d.update(json.load(f))
        except Exception:
            pass
    return d


def _save(d: dict) -> None:
    d["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, STATE_FILE)


def get() -> dict:
    return _load()


def set_flag(key: str, value) -> dict:
    if key not in DEFAULTS:
        raise KeyError(f"unknown ui flag: {key}")
    d = _load()
    d[key] = value
    _save(d)
    return d


if __name__ == "__main__":
    print(json.dumps(get(), indent=2))
