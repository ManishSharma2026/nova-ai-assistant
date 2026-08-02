"""
head_gestures.py — nod yes, shake no.

Reads the orientation stream from ./headtrack (Swift, CoreMotion) and detects
two gestures. That is deliberately all: head tracking is low bandwidth, and
its natural vocabulary is yes / no / I'm here — not commands. Trying to push
past that is where these things get frustrating.

Where it earns its place: Nova's whole design is propose-then-confirm.
"Update gym to 7pm?" — nodding is faster than reaching for the keyboard, and
you hit that flow a dozen times a day.

    swiftc -O -o headtrack headtrack.swift
    python3 head_gestures.py

DRIFT: IMU heading wanders over minutes, so absolute direction is useless.
Everything here works on RELATIVE motion inside a short window, which is
immune to drift.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
from collections import deque

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BINARY = os.path.join(BASE_DIR, "headtrack")

WINDOW = 1.2                 # seconds of history to reason over
NOD_MIN = math.radians(float(os.getenv("NOVA_NOD_DEG", "11")))
SHAKE_MIN = math.radians(float(os.getenv("NOVA_SHAKE_DEG", "13")))
COOLDOWN = 1.1               # one gesture per this long


def _extremes(vals):
    """Peak-to-trough and the order they happened in."""
    if len(vals) < 4:
        return 0.0, 0
    lo = min(vals)
    hi = max(vals)
    return hi - lo, vals.index(lo) - vals.index(hi)


def _crossings(vals, centre, thresh):
    """How many times the signal swings past centre by more than thresh."""
    n, side = 0, 0
    for v in vals:
        s = 1 if v > centre + thresh else -1 if v < centre - thresh else 0
        if s and s != side:
            if side:
                n += 1
            side = s
    return n


class HeadGestures:
    def __init__(self, on_nod=None, on_shake=None, on_sample=None):
        self.on_nod = on_nod
        self.on_shake = on_shake
        self.on_sample = on_sample
        self.buf = deque(maxlen=180)      # ~3s at 60Hz
        self.proc = None
        self.running = False
        self._last_fire = 0.0

    # ── availability ─────────────────────────────────────────────────────

    @staticmethod
    def available() -> tuple[bool, str]:
        if not os.path.exists(BINARY):
            return False, ("headtrack not built — run:\n"
                           "   swiftc -O -o headtrack headtrack.swift")
        try:
            r = subprocess.run([BINARY, "--check"], capture_output=True,
                               text=True, timeout=8)
            if r.returncode == 0 and '"available":true' in r.stdout:
                return True, "ready"
            return False, (r.stderr.strip() or
                           "sensors not available — connect AirPods and play "
                           "audio so the route is active, then retry")
        except Exception as e:
            return False, str(e)

    # ── detection ────────────────────────────────────────────────────────

    def _analyse(self):
        now = time.time()
        if now - self._last_fire < COOLDOWN:
            return
        recent = [s for s in self.buf if now - s["t"] < WINDOW]
        if len(recent) < 12:
            return

        pitch = [s["pitch"] for s in recent]
        yaw = [s["yaw"] for s in recent]

        p_range, _ = _extremes(pitch)
        y_range, _ = _extremes(yaw)

        p_mid = (max(pitch) + min(pitch)) / 2
        y_mid = (max(yaw) + min(yaw)) / 2

        # A shake oscillates: yaw must cross its midpoint at least twice.
        # A nod is a single down-up in pitch. Requiring the crossing count
        # is what stops simply turning to look at something registering.
        y_cross = _crossings(yaw, y_mid, SHAKE_MIN * 0.35)
        p_cross = _crossings(pitch, p_mid, NOD_MIN * 0.35)

        if y_range > SHAKE_MIN and y_cross >= 2 and y_range > p_range * 1.3:
            self._last_fire = now
            self.buf.clear()
            if self.on_shake:
                self.on_shake(math.degrees(y_range))
            return

        if p_range > NOD_MIN and p_cross >= 1 and p_range > y_range * 1.2:
            self._last_fire = now
            self.buf.clear()
            if self.on_nod:
                self.on_nod(math.degrees(p_range))

    # ── stream ───────────────────────────────────────────────────────────

    def _read(self):
        for line in self.proc.stdout:
            if not self.running:
                break
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                s = json.loads(line)
            except Exception:
                continue
            if "pitch" not in s:
                continue
            self.buf.append(s)
            if self.on_sample:
                self.on_sample(s)
            self._analyse()

    def start(self) -> bool:
        ok, why = self.available()
        if not ok:
            print(f"⚠️  head tracking unavailable: {why}")
            return False
        self.proc = subprocess.Popen([BINARY], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True,
                                     bufsize=1)
        self.running = True
        threading.Thread(target=self._read, daemon=True).start()
        print("🎧 head tracking on — nod for yes, shake for no")
        return True

    def stop(self):
        self.running = False
        if self.proc:
            self.proc.terminate()
            self.proc = None

    def ask(self, question: str, timeout: float = 8.0) -> bool | None:
        """
        Ask, wait for a nod or a shake. True / False / None on timeout.
        This is the whole point of the module.
        """
        print(f"   {question}  (nod = yes, shake = no)")
        answer = {}
        done = threading.Event()

        old_nod, old_shake = self.on_nod, self.on_shake
        self.on_nod = lambda d: (answer.setdefault("v", True), done.set())
        self.on_shake = lambda d: (answer.setdefault("v", False), done.set())
        try:
            done.wait(timeout)
        finally:
            self.on_nod, self.on_shake = old_nod, old_shake
        return answer.get("v")


if __name__ == "__main__":
    ok, why = HeadGestures.available()
    print(f"\nheadtrack: {'ready' if ok else 'NOT AVAILABLE'}")
    if not ok:
        print(f"  {why}\n")
        print("If AirPods 4 turn out not to expose CoreMotion, this is where")
        print("you will find out — nothing else depends on it.")
        sys.exit(1)

    hg = HeadGestures(
        on_nod=lambda d: print(f"   ✓ NOD    ({d:.0f}° of pitch)"),
        on_shake=lambda d: print(f"   ✗ SHAKE  ({d:.0f}° of yaw)"),
    )
    if not hg.start():
        sys.exit(1)

    print("\nTry nodding, then shaking. Ctrl-C to stop.\n")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        hg.stop()
        print("\nStopped.")
