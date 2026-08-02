"""
phone.py — what Nova can and cannot do to your phone.

BE CLEAR ABOUT THE LIMIT FIRST
iOS deliberately does not allow a computer to reach out and drive your phone.
There is no API for "open YouTube on his iPhone now". That is not a gap we can
engineer around — it is the sandbox, and it is the reason your phone is hard
to hijack.

So the split is:

  WORKS TODAY, no setup
    Sending iMessages and SMS — through the Messages app on your Mac, which
    is already signed into your account. Nova composes, macOS delivers.
    FaceTime calls, the same way.

  WORKS WITH A TAP
    Anything on the phone itself. Nova sends a push; you tap it; a Shortcut
    runs and opens YouTube, plays a playlist, sets a timer, whatever. The tap
    is required by iOS, not by us.

  DOES NOT WORK
    Silent, unattended control of the phone. Anyone claiming otherwise is
    describing a jailbreak.

Sending a message is consequential — it leaves your machine and reaches
another person. It goes through guard.py and asks first, always.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.parse

NTFY_TOPIC = os.getenv("NOVA_NTFY_TOPIC", "")     # free push, no account


def _osascript(script: str, timeout: int = 15) -> tuple[bool, str]:
    if sys.platform != "darwin":
        return False, "not macOS"
    if not shutil.which("osascript"):
        return False, "osascript missing"
    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            return False, (r.stderr or "").strip()
        return True, (r.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return False, "timed out"
    except Exception as e:
        return False, str(e)


# ── messages ──────────────────────────────────────────────────────────────

def send_message(to: str, text: str) -> str:
    """
    Send via the Messages app on your Mac. Goes out as iMessage if the
    recipient has it, SMS otherwise (if Text Message Forwarding is on).

    Needs Automation permission the first time:
    System Settings > Privacy & Security > Automation > Terminal > Messages.
    """
    if not to or not text:
        return "Need both a recipient and something to say."

    esc = text.replace("\\", "\\\\").replace('"', '\\"')
    who = to.replace('"', '\\"')
    script = f'''
    tell application "Messages"
        set svc to 1st account whose service type = iMessage
        set target to participant "{who}" of svc
        send "{esc}" to target
    end tell'''

    ok, err = _osascript(script)
    if ok:
        return f"Sent to {to}."

    # iMessage unavailable for that number — try whatever service is default
    fallback = f'''
    tell application "Messages"
        send "{esc}" to buddy "{who}"
    end tell'''
    ok2, err2 = _osascript(fallback)
    if ok2:
        return f"Sent to {to}."
    return (f"Could not send: {err or err2}. "
            "Check System Settings > Privacy & Security > Automation, "
            "and that Messages is signed in.")


def facetime(who: str, audio_only: bool = True) -> str:
    scheme = "facetime-audio" if audio_only else "facetime"
    ok, err = _osascript(f'open location "{scheme}://{who}"')
    return f"Calling {who}." if ok else f"Could not call: {err}"


# ── phone, via a push you tap ─────────────────────────────────────────────

def push(title: str, message: str, url: str = "", shortcut: str = "") -> str:
    """
    Send a notification to your phone. Free, no account: install the ntfy app,
    subscribe to a topic, set NOVA_NTFY_TOPIC.

    Tapping it can open a URL or run a Shortcut — which is how Nova reaches
    the phone at all. The tap is iOS's requirement, not ours.
    """
    if not NTFY_TOPIC:
        return ("No push topic set. Install ntfy, pick a topic name, then "
                "export NOVA_NTFY_TOPIC=your-topic-name")
    try:
        import requests

        headers = {"Title": title}
        click = url or (shortcut_url(shortcut) if shortcut else "")
        if click:
            headers["Click"] = click
        r = requests.post(f"https://ntfy.sh/{NTFY_TOPIC}",
                          data=message.encode("utf-8"),
                          headers=headers, timeout=10)
        r.raise_for_status()
        return f"Sent to your phone: {title}"
    except Exception as e:
        return f"Could not push: {e}"


def shortcut_url(name: str, text: str = "") -> str:
    """A link that runs a Shortcut on the phone when tapped."""
    q = {"name": name}
    if text:
        q["input"] = "text"
        q["text"] = text
    return "shortcuts://run-shortcut?" + urllib.parse.urlencode(q)


def open_on_phone(what: str) -> str:
    """
    Ask the phone to open something. Sends a push; you tap it.

    Deep links for the common cases, so it lands in the app rather than a
    browser tab.
    """
    w = what.strip()
    low = w.lower()
    links = {
        "youtube": "youtube://",
        "spotify": "spotify://",
        "maps": "maps://",
        "music": "music://",
        "photos": "photos-redirect://",
        "settings": "App-Prefs://",
    }
    if low in links:
        return push("Open " + low.title(), "Tap to open", url=links[low])
    if low.startswith("http"):
        return push("Open link", w[:80], url=w)
    if " " in low and ("youtube" in low or "search" in low):
        term = low.replace("youtube", "").replace("search", "").strip()
        return push("YouTube", term,
                    url="youtube://results?search_query=" +
                        urllib.parse.quote(term))
    return push("Open " + w, "Tap to open", url=shortcut_url(w))


def available() -> dict:
    return {
        "messages": sys.platform == "darwin" and bool(shutil.which("osascript")),
        "push": bool(NTFY_TOPIC),
        "note": "phone actions need a tap — iOS does not allow remote control",
    }


if __name__ == "__main__":
    a = available()
    print(f"Messages via Mac : {'ready' if a['messages'] else 'unavailable'}")
    print(f"Push to phone    : {'ready' if a['push'] else 'set NOVA_NTFY_TOPIC'}")
    print(f"\n{a['note']}")
    print("\nExample shortcut link:")
    print("  ", shortcut_url("Play Focus Playlist"))
