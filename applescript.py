"""
applescript.py — the general case. Cass can drive any scriptable Mac app.

Up to now every capability was a hand-written tool: play, pause, move a
window, close a tab. That approach never finishes — every new app is another
tool, and anything not anticipated is simply impossible. macOS already has a
universal automation layer, and this exposes it.

What that actually means: Notes, Reminders, Mail, Messages, Safari, Finder,
Photos, Preview, Keynote, Numbers, Calendar, Terminal, Music, TV — and via
System Events, anything at all with a window, menu or button.

    "make a note about the interview"
    "add milk to my shopping list in Reminders"
    "how many unread emails do I have"
    "empty the trash"
    "set my desktop to that image"
    "click the Save button"

────────────────────────────────────────────────────────────────────────────
THIS IS THE LARGEST CAPABILITY IN THE PROJECT AND THE LARGEST RISK
────────────────────────────────────────────────────────────────────────────
AppleScript can do essentially anything you can do by hand. The protections
are the same three that guard run_command, and they matter more here:

  DENYLIST      Patterns that destroy data, exfiltrate, or bypass the other
                guards. A speed bump against a confused model, not a wall
                against a determined one.

  CONFIRMATION  You see the script before it runs. This is the layer that
                actually holds — an injected instruction can make Cass WANT
                to run something; it cannot make you approve it.

  TAINT         Locked entirely for any turn that has read untrusted content.

Everything is logged to computer.log.
"""

from __future__ import annotations

import os
import re
import subprocess
import time

BASE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(BASE, "computer.log")
TIMEOUT = int(os.getenv("NOVA_APPLESCRIPT_TIMEOUT", "45"))


class Refused(Exception):
    """Blocked on purpose. Message is shown verbatim."""


# Substring checks against the lowercased script.
DENY = (
    # destroying data without the Trash
    "do shell script \"rm ", "do shell script \"sudo", "'rm -rf",
    "delete every file", "erase disk", "diskutil erase",
    # reaching the credentials the file tools already refuse
    ".ssh/", "keychain", "id_rsa", ".aws/credentials", "security find-",
    # turning off the things that protect you
    "spctl --master-disable", "csrutil disable", "tccutil reset",
    "set gatekeeper", "disable firewall",
    # sending on your behalf without going through the confirmed tools
    "send message", "send email", "send the message",
    # privilege escalation
    "with administrator privileges", "do shell script \"sudo",
)

DENY_RE = (
    (re.compile(r"delete\s+(every|all)\s+\w+\s+of\s+(disk|startup disk|folder \")"),
     "bulk delete"),
    (re.compile(r"do shell script.*\|\s*(sh|bash|python)"), "piping into a shell"),
    (re.compile(r"\bquit\s+every\s+application\b"), "quitting everything"),
)

# Apps worth naming when Cass is asked what it can control.
COMMON = ("Finder", "Notes", "Reminders", "Mail", "Messages", "Safari",
          "Google Chrome", "Music", "TV", "Photos", "Preview", "Calendar",
          "Contacts", "System Events", "Terminal", "Keynote", "Numbers",
          "Pages", "Spotify", "Visual Studio Code")


def _log(script: str, ok: bool, detail: str = "") -> None:
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            one = " ".join(script.split())[:300]
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                    f"{'OK ' if ok else 'REF'}  applescript  {one}  {detail[:120]}\n")
    except Exception:
        pass


def _denied(script: str) -> str | None:
    low = script.lower()
    for bad in DENY:
        if bad in low:
            return bad.strip()
    for pat, why in DENY_RE:
        if pat.search(low):
            return why
    return None


def run(script: str) -> str:
    """
    Run an AppleScript and return whatever it produced.

    Errors come back as readable text rather than exceptions — the result is
    fed straight to the model, and "the app is not running" is something it
    can act on, while a traceback is not.
    """
    script = (script or "").strip()
    if not script:
        return "Empty script."

    bad = _denied(script)
    if bad:
        _log(script, False, f"denied: {bad}")
        raise Refused(f"I won't run that — it matches '{bad}' on my refuse "
                      f"list. Do it by hand if you're sure.")

    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        _log(script, False, "timeout")
        return f"That took longer than {TIMEOUT}s, so I stopped it."
    except Exception as e:
        _log(script, False, str(e))
        return f"Couldn't run that: {e}"

    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()

    if r.returncode != 0:
        _log(script, False, err)
        low = err.lower()
        if "not allowed" in low or "assistive" in low or "-25211" in low:
            return ("macOS is blocking that — Privacy & Security > "
                    "Accessibility, and add whatever is running Cass.")
        if "-1743" in err or "not authorised" in low or "not authorized" in low:
            return ("macOS needs Automation permission for that app — "
                    "Privacy & Security > Automation.")
        if "can't get application" in low or "-600" in err:
            return "That app isn't running."
        return f"AppleScript error: {err[:200]}"

    _log(script, True)
    return out or "Done."


def can_control() -> str:
    """Which of the common apps are actually installed."""
    import glob

    found = []
    for app in COMMON:
        if app == "System Events":
            found.append(app)
            continue
        for d in ("/Applications", "/System/Applications",
                  "/System/Applications/Utilities",
                  os.path.expanduser("~/Applications")):
            if os.path.exists(f"{d}/{app}.app"):
                found.append(app)
                break
    others = len(glob.glob("/Applications/*.app")) - len(found)
    return (f"I can drive: {', '.join(found)}"
            f"{f', and roughly {others} other installed apps' if others > 0 else ''}. "
            f"Anything with a window or a menu can be controlled through "
            f"System Events.")


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        print(run(" ".join(sys.argv[1:])))
    else:
        print(can_control())
