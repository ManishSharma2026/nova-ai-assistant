"""
hotkey.py — push-to-talk, including the squeeze on your AirPods.

Pressing an AirPods stem sends a play/pause media key to macOS. Listening for
that gives Nova a physical talk button in your ear: no wake word, nothing to
mishear, no always-on microphone, and it works from anywhere in the house.

Strictly better than a wake word for deliberate requests. Keep the wake word
for hands-busy moments; use this when you mean it.

    pip install pynput
    python3 hotkey.py            # test what it sees
    NOVA_HOTKEY=f13 python3 hotkey.py

macOS will ask for Accessibility permission the first time — System Settings
> Privacy & Security > Accessibility. Without it, key events are invisible to
Python and this silently does nothing.

AUDIO ROUTING, worth knowing:
Using AirPods as the microphone forces the whole link to a call codec (16kHz
mono), which wrecks output quality. Use the built-in mic for input and
AirPods for output only — Whisper wants 16kHz anyway, so you lose nothing.
"""

from __future__ import annotations

import os
import sys
import threading
import time

# Which key to listen for. AirPods stem -> media play/pause.
HOTKEY = os.getenv("NOVA_HOTKEY", "media_play_pause").lower()

# Squeezing sends press+release fast; a double squeeze sends two. Collapse
# anything inside this window into one trigger.
DEBOUNCE = float(os.getenv("NOVA_HOTKEY_DEBOUNCE", "0.45"))


class PushToTalk:
    """
    Calls on_press when the key goes down and on_release when it comes up, so
    you can do either hold-to-talk or tap-to-toggle.
    """

    def __init__(self, on_press=None, on_release=None, key: str | None = None):
        self.on_press = on_press
        self.on_release = on_release
        self.key = (key or HOTKEY).lower()
        self._last = 0.0
        self._down = False
        self._listener = None

    def _matches(self, k) -> bool:
        name = getattr(k, "name", None) or getattr(k, "char", None) or str(k)
        name = str(name).lower().replace("key.", "")
        if self.key in ("media_play_pause", "play_pause", "airpods"):
            return name in ("media_play_pause", "media_play", "play_pause")
        return name == self.key

    def _press(self, k):
        if not self._matches(k):
            return
        now = time.time()
        if now - self._last < DEBOUNCE:
            return
        self._last = now
        if not self._down:
            self._down = True
            if self.on_press:
                try:
                    self.on_press()
                except Exception as e:
                    print(f"⚠️  hotkey handler: {e}")

    def _release(self, k):
        if not self._matches(k) or not self._down:
            return
        self._down = False
        if self.on_release:
            try:
                self.on_release()
            except Exception as e:
                print(f"⚠️  hotkey handler: {e}")

    def start(self) -> bool:
        try:
            from pynput import keyboard
        except ImportError:
            print("⚠️  pynput not installed — run: pip install pynput")
            return False

        try:
            self._listener = keyboard.Listener(
                on_press=self._press, on_release=self._release)
            self._listener.daemon = True
            self._listener.start()
        except Exception as e:
            print(f"⚠️  could not start key listener: {e}")
            if sys.platform == "darwin":
                print("   macOS needs Accessibility permission:")
                print("   System Settings > Privacy & Security > Accessibility")
            return False

        print(f"🎧 push-to-talk armed on '{self.key}'"
              + ("  (squeeze an AirPod)" if "play" in self.key else ""))
        return True

    def stop(self):
        if self._listener:
            self._listener.stop()
            self._listener = None


def listen_once(on_text=None) -> str:
    """
    One squeeze -> record -> transcribe -> return the text. Blocks until a
    trigger arrives, so it is easy to drop into an existing loop.
    """
    got = threading.Event()

    ptt = PushToTalk(on_press=got.set)
    if not ptt.start():
        return ""

    print("   waiting for a squeeze... (Ctrl-C to stop)")
    got.wait()
    ptt.stop()

    try:
        from voice_input import calibrate_noise, record_and_listen

        text = record_and_listen(noise_floor=calibrate_noise(0.6),
                                 max_seconds=20.0,
                                 start_message="🎤 listening...")
    except Exception as e:
        print(f"⚠️  could not record: {e}")
        return ""

    if on_text and text:
        on_text(text)
    return text


if __name__ == "__main__":
    print("\nPress your hotkey to test. Squeeze an AirPod if they are connected.")
    print(f"Listening for: {HOTKEY}\n")

    n = [0]

    def pressed():
        n[0] += 1
        print(f"   ✓ trigger {n[0]}  — Nova would start listening here")

    ptt = PushToTalk(on_press=pressed)
    if not ptt.start():
        raise SystemExit(1)

    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        ptt.stop()
        print(f"\nStopped after {n[0]} trigger(s).")
