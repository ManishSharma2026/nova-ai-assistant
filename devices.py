"""
devices.py — power and presence across your machines.

The suit-diagnostics readout. Every device Nova knows about reports its
battery and when it last checked in, so you can glance at the HUD and see
what is alive, what is charging, and what is about to die.

How each device reports:

  This machine   read directly with `pmset -g batt`, no setup
  iPhone         Shortcuts automation POSTing to /device/battery
  Dell / others  a cron or launchd job hitting the same endpoint

Presence matters as much as charge. A device that has not checked in for an
hour is either off or off-network, and that is worth knowing — it is exactly
why "open Chrome" ends up queued instead of running.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEVICES_FILE = os.getenv("NOVA_DEVICES_FILE", os.path.join(BASE_DIR, "nova_devices.json"))

STALE_MINUTES = 20        # no check-in for this long -> treat as offline


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load() -> dict:
    if not os.path.exists(DEVICES_FILE):
        return {}
    try:
        with open(DEVICES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save(d: dict) -> None:
    tmp = DEVICES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, DEVICES_FILE)


def report(name: str, level: int, charging: bool = False, kind: str = "") -> dict:
    """Record a check-in. Called by the local reader and by remote devices."""
    d = _load()
    entry = {
        "name": name,
        "level": max(0, min(100, int(level))),
        "charging": bool(charging),
        "kind": kind or ("phone" if "phone" in name.lower() else "computer"),
        "seen": _now(),
    }
    d[name.lower()] = entry
    _save(d)
    return entry


def read_local() -> dict | None:
    """
    This machine's own battery. macOS only; a desktop with no battery
    returns None rather than pretending.
    """
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(["pmset", "-g", "batt"],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None

    m = re.search(r"(\d{1,3})%", out)
    if not m:
        return None

    charging = ("AC Power" in out) or ("charging" in out.lower()
                                       and "discharging" not in out.lower())
    name = os.getenv("NOVA_DEVICE_NAME", "")
    if not name:
        try:
            name = subprocess.run(["scutil", "--get", "ComputerName"],
                                  capture_output=True, text=True,
                                  timeout=5).stdout.strip() or "This Mac"
        except Exception:
            name = "This Mac"

    return report(name, int(m.group(1)), charging, "computer")


def all_devices() -> list[dict]:
    """Everything known, freshest first, each marked online or stale."""
    read_local()          # keep this machine current on every read
    now = datetime.now(timezone.utc)
    out = []
    for e in _load().values():
        try:
            age = (now - datetime.fromisoformat(e["seen"])).total_seconds() / 60
        except Exception:
            age = 9999
        out.append({**e, "minutes_ago": round(age), "online": age < STALE_MINUTES})
    return sorted(out, key=lambda x: x["minutes_ago"])


def summary() -> str:
    """One line for the model to read out loud."""
    devs = all_devices()
    if not devs:
        return "No devices are reporting battery yet."
    parts = []
    for d in devs:
        s = f"{d['name']} {d['level']}%"
        if d["charging"]:
            s += " charging"
        if not d["online"]:
            s += f" (last seen {d['minutes_ago']}m ago)"
        parts.append(s)
    return "; ".join(parts)


def low_devices(threshold: int = 25) -> list[dict]:
    return [d for d in all_devices()
            if d["level"] <= threshold and not d["charging"] and d["online"]]


if __name__ == "__main__":
    local = read_local()
    print("this machine:", local or "no battery detected")
    print("\nall devices:")
    for d in all_devices():
        flag = "online" if d["online"] else f"stale {d['minutes_ago']}m"
        chg = " ⚡" if d["charging"] else ""
        print(f"   {d['name']:<20} {d['level']:>3}%{chg}  [{flag}]")
    low = low_devices()
    if low:
        print("\nlow:", ", ".join(f"{d['name']} {d['level']}%" for d in low))
