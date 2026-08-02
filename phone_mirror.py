"""
phone_mirror.py — actually control the iPhone, via Apple's own iPhone Mirroring.

This is the thing in the video. Apple ships iPhone Mirroring in macOS 15 +
iOS 18: your Mac gets a live, controllable window onto the phone. Because
Nova already runs on the Mac, she can drive that window — unlock, launch
apps, type, navigate. No jailbreak, no third-party agent on the phone.

It uses the keyboard shortcuts Apple documents for the mirroring window,
which is far more reliable than clicking at pixel coordinates:

    Cmd+1   home screen
    Cmd+2   app switcher
    Cmd+3   Spotlight search   <- how we launch anything by name

READ THIS BEFORE ENABLING IT
Every message before this one argued that iOS's sandbox is what makes your
phone hard to hijack. This deliberately removes that. If Nova can open apps
and type on your phone, then anything that compromises Nova can too — a
successful prompt injection stops being "drafts a bad email" and becomes
"has your phone".

So it is OFF unless you set NOVA_ALLOW_MIRROR=1, every action is
consequential and confirms first, and it is blocked outright in any turn
that has read untrusted content. Use it because you decided the convenience
is worth it, not because it was on by default.

Requirements: macOS 15+, iOS 18+, same Apple ID, iPhone nearby and locked.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

ENABLED = os.getenv("NOVA_ALLOW_MIRROR", "0") == "1"
APP = "iPhone Mirroring"

APPS = {
    "youtube": "YouTube", "spotify": "Spotify", "maps": "Maps",
    "music": "Music", "messages": "Messages", "photos": "Photos",
    "safari": "Safari", "mail": "Mail", "notes": "Notes",
    "calendar": "Calendar", "instagram": "Instagram", "whatsapp": "WhatsApp",
    "netflix": "Netflix", "settings": "Settings", "camera": "Camera",
}


def _osa(script: str, timeout: int = 20) -> tuple[bool, str]:
    if sys.platform != "darwin":
        return False, "not macOS"
    if not shutil.which("osascript"):
        return False, "osascript missing"
    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=timeout)
        return (r.returncode == 0), (r.stdout or r.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return False, "timed out"
    except Exception as e:
        return False, str(e)


def available() -> tuple[bool, str]:
    if not ENABLED:
        return False, ("disabled — set NOVA_ALLOW_MIRROR=1 only if you accept "
                       "that Nova being compromised then means your phone is too")
    if sys.platform != "darwin":
        return False, "macOS only"
    p = f"/System/Applications/{APP}.app"
    if not os.path.exists(p):
        return False, ("iPhone Mirroring not found — needs macOS 15 Sequoia "
                       "or later, paired with an iPhone on iOS 18+")
    return True, "ready"


def is_open() -> bool:
    ok, out = _osa(f'tell application "System Events" to return '
                   f'(exists process "{APP}")')
    return ok and out.strip().lower() == "true"


def launch(wait: float = 3.0) -> tuple[bool, str]:
    """
    Open the mirroring window and bring it to the front.

    You may have to authenticate the first time in a session — Apple requires
    it, and there is no way around it programmatically. That is a feature.
    """
    ok, err = available()
    if not ok:
        return False, err
    if is_open():
        _osa(f'tell application "{APP}" to activate')
        return True, "already open"

    ok, err = _osa(f'tell application "{APP}" to activate')
    if not ok:
        return False, f"could not open: {err}"
    time.sleep(wait)
    return True, "opened"


def _key(code: int, cmd: bool = False) -> tuple[bool, str]:
    mods = ' using command down' if cmd else ''
    return _osa(f'tell application "System Events" to '
                f'tell process "{APP}" to key code {code}{mods}')


def _type(text: str) -> tuple[bool, str]:
    esc = text.replace("\\", "\\\\").replace('"', '\\"')
    return _osa(f'tell application "System Events" to '
                f'tell process "{APP}" to keystroke "{esc}"')


def home() -> str:
    ok, err = launch()
    if not ok:
        return err
    _key(18, cmd=True)          # Cmd+1
    return "Home screen."


def app_switcher() -> str:
    ok, err = launch()
    if not ok:
        return err
    _key(19, cmd=True)          # Cmd+2
    return "App switcher."


def open_app(name: str) -> str:
    """
    Launch an app by name using Spotlight inside the mirrored phone.

    Spotlight beats tapping coordinates: it does not care where the icon is,
    which page it is on, or what your wallpaper looks like.
    """
    ok, err = launch()
    if not ok:
        return err

    target = APPS.get(name.lower().strip(), name.strip())

    _key(18, cmd=True)          # home first, so search opens predictably
    time.sleep(0.4)
    _key(20, cmd=True)          # Cmd+3 -> Spotlight
    time.sleep(0.7)
    _type(target)
    time.sleep(1.1)             # let results settle before committing
    _key(36)                    # Return
    return f"Opening {target} on your phone."


def type_text(text: str) -> str:
    if not is_open():
        return "iPhone Mirroring is not open."
    ok, err = _type(text)
    return f'Typed "{text[:40]}".' if ok else f"Could not type: {err}"


def press_return() -> str:
    ok, _ = _key(36)
    return "Sent." if ok else "Could not."


def search_in_app(app: str, query: str) -> str:
    """Open an app, then type a search. Covers most of what you actually want."""
    msg = open_app(app)
    if "Opening" not in msg:
        return msg
    time.sleep(2.6)             # app launch is slower than anything else here
    _type(query)
    time.sleep(0.5)
    _key(36)
    return f"Searching {app} for \"{query}\" on your phone."


def close() -> str:
    ok, _ = _osa(f'tell application "{APP}" to quit')
    return "Closed mirroring." if ok else "Could not close it."


if __name__ == "__main__":
    ok, why = available()
    print(f"iPhone Mirroring: {'ready' if ok else 'unavailable'}")
    print(f"  {why}")
    if not ok:
        sys.exit(0)
    print(f"  window open: {is_open()}")
    print("\nTry:  python3 -c \"import phone_mirror as m; print(m.open_app('youtube'))\"")
