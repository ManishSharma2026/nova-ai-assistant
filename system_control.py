"""
system_control.py — the small Mac things you do constantly.

Clipboard, window arrangement, Do Not Disturb, wifi, bluetooth, sleep. None
of these are impressive individually; together they are most of the fiddling
that interrupts actual work.

Everything here is AppleScript or a shell one-liner. No permissions beyond
Accessibility for the window commands, which macOS will prompt for the first
time you move something.
"""

from __future__ import annotations

import subprocess


def _osa(script: str, timeout: int = 15) -> tuple[bool, str]:
    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout or r.stderr or "").strip()
    except Exception as e:
        return False, str(e)


# ── clipboard ─────────────────────────────────────────────────────────────

def clipboard_read(limit: int = 4000) -> str:
    try:
        r = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=10)
        text = (r.stdout or "").strip()
        if not text:
            return "Clipboard is empty (or holding something that isn't text)."
        return text[:limit] + ("\n… (truncated)" if len(text) > limit else "")
    except Exception as e:
        return f"Couldn't read the clipboard: {e}"


def clipboard_write(text: str) -> str:
    try:
        subprocess.run(["pbcopy"], input=text, text=True, check=True, timeout=10)
        return f"Copied {len(text)} characters."
    except Exception as e:
        return f"Couldn't copy: {e}"


# ── windows ───────────────────────────────────────────────────────────────
# Halves and quarters cover almost everything. Anything more elaborate is
# better done by a window manager than by an assistant.

_POSITIONS = {
    "left": (0.0, 0.0, 0.5, 1.0),   "right": (0.5, 0.0, 0.5, 1.0),
    "top": (0.0, 0.0, 1.0, 0.5),    "bottom": (0.0, 0.5, 1.0, 0.5),
    "full": (0.0, 0.0, 1.0, 1.0),   "maximise": (0.0, 0.0, 1.0, 1.0),
    "maximize": (0.0, 0.0, 1.0, 1.0),
    "top left": (0.0, 0.0, 0.5, 0.5),     "top right": (0.5, 0.0, 0.5, 0.5),
    "bottom left": (0.0, 0.5, 0.5, 0.5),  "bottom right": (0.5, 0.5, 0.5, 0.5),
    "centre": (0.2, 0.15, 0.6, 0.7), "center": (0.2, 0.15, 0.6, 0.7),
}


# What people say -> what the process is actually called. The process name is
# NOT the app name: Visual Studio Code runs as "Code", and `tell process
# "Visual Studio Code"` fails while looking perfectly reasonable.
_PROCESS_ALIASES = {
    "vs code": "Code", "vscode": "Code", "visual studio code": "Code",
    "code": "Code", "editor": "Code", "code editor": "Code",
    "chrome": "Google Chrome", "browser": "Google Chrome",
    "this": "Google Chrome", "cass": "Google Chrome", "nova": "Google Chrome",
    "terminal": "Terminal", "spotify": "Spotify", "safari": "Safari",
    "finder": "Finder", "notes": "Notes", "messages": "Messages",
    "mail": "Mail", "calendar": "Calendar", "music": "Music",
    "slack": "Slack", "discord": "Discord", "zoom": "zoom.us",
}


def _running_processes() -> list[str]:
    ok, out = _osa('tell application "System Events" to return name of every '
                   'process whose background only is false')
    return [p.strip() for p in out.split(",")] if ok and out else []


def _resolve_process(app: str) -> str | None:
    """Find the running process someone means by `app`."""
    want = app.lower().strip()
    procs = _running_processes()
    if not procs:
        return None

    alias = _PROCESS_ALIASES.get(want)
    if alias:
        for p in procs:
            if p.lower() == alias.lower():
                return p

    for p in procs:                       # exact
        if p.lower() == want:
            return p
    for p in procs:                       # contains
        if want in p.lower() or p.lower() in want:
            return p
    return None


def move_window(app: str, where: str) -> str:
    spot = _POSITIONS.get(where.lower().strip())
    if not spot:
        opts = sorted(set(_POSITIONS) - {"maximize", "center"})
        return f"I can do: {', '.join(opts)}."

    proc = _resolve_process(app)
    if not proc:
        running = ", ".join(_running_processes()[:8])
        return f"'{app}' isn't open. Running right now: {running}"

    fx, fy, fw, fh = spot
    # Read the position back afterwards and compare. The old version returned
    # success whenever osascript exited 0 — and it exits 0 even when the move
    # silently does nothing, so Cass confidently announced windows had moved
    # while the screen was unchanged. Claiming success you have not verified
    # is worse than failing.
    ok, out = _osa(f'''
        tell application "Finder" to set b to bounds of window of desktop
        set W to item 3 of b
        set H to item 4 of b
        tell application "System Events"
            tell process "{proc}"
                set frontmost to true
                delay 0.15
                if (count of windows) is 0 then return "NOWINDOW"
                set position of window 1 to {{(W * {fx}) as integer, (H * {fy} + 25) as integer}}
                set size of window 1 to {{(W * {fw}) as integer, (H * {fh} - 25) as integer}}
                delay 0.15
                set p to position of window 1
                return ((item 1 of p) as string) & "," & ((item 2 of p) as string)
            end tell
        end tell''')

    low = (out or "").lower()
    if "not allowed" in low or "assistive" in low or "-25211" in low:
        return ("macOS is blocking that — System Settings > Privacy & "
                "Security > Accessibility, switch on Terminal.")
    if "nowindow" in low:
        return f"{proc} has no open window to move."
    if not ok:
        return f"Couldn't move {proc}: {out[:80]}"

    try:
        got_x = int(out.split(",")[0])
    except Exception:
        return f"Moved {proc}, but couldn't confirm it."

    # Left half should land near x=0; right half near half the screen width.
    if fx == 0.0 and got_x > 120:
        return (f"{proc} didn't move — it may be full-screen. Take it out of "
                f"full screen first (green button or ctrl+cmd+F).")
    if fx > 0.0 and got_x < 60:
        return f"{proc} didn't move — it may be full-screen or locked in place."

    return f"{proc} is now on the {where}."


def front_app() -> str:
    ok, out = _osa('tell application "System Events" to return name of '
                   'first process whose frontmost is true')
    return out if ok else "Couldn't tell."


# ── system toggles ────────────────────────────────────────────────────────

def do_not_disturb(on: bool = True) -> str:
    # Shortcuts is the only supported route on recent macOS; the old defaults
    # write no longer works and fails silently, which is worse than an error.
    name = "Turn On Do Not Disturb" if on else "Turn Off Do Not Disturb"
    try:
        r = subprocess.run(["shortcuts", "run", name],
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0:
            return f"Do Not Disturb {'on' if on else 'off'}."
    except Exception:
        pass
    return (f"I need a Shortcut called '{name}' to do that. Make one in the "
            f"Shortcuts app with the 'Set Focus' action — takes a minute, "
            f"then this works forever.")


def wifi(on: bool | None = None) -> str:
    if on is None:
        r = subprocess.run(["networksetup", "-getairportpower", "en0"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or "Couldn't check wifi."
    state = "on" if on else "off"
    r = subprocess.run(["networksetup", "-setairportpower", "en0", state],
                       capture_output=True, text=True, timeout=10)
    return f"Wifi {state}." if r.returncode == 0 else "Couldn't change wifi."


def bluetooth(on: bool | None = None) -> str:
    try:
        if on is None:
            r = subprocess.run(["blueutil", "-p"], capture_output=True,
                               text=True, timeout=10)
            return "Bluetooth is on." if r.stdout.strip() == "1" else "Bluetooth is off."
        r = subprocess.run(["blueutil", "-p", "1" if on else "0"],
                           capture_output=True, timeout=10)
        return f"Bluetooth {'on' if on else 'off'}."
    except FileNotFoundError:
        return "That needs blueutil — brew install blueutil."
    except Exception as e:
        return f"Couldn't: {e}"


def sleep_screen() -> str:
    ok, _ = _osa('tell application "System Events" to start current screen saver')
    return "Screen locked." if ok else "Couldn't lock the screen."


def battery() -> str:
    try:
        r = subprocess.run(["pmset", "-g", "batt"], capture_output=True,
                           text=True, timeout=10)
        import re
        m = re.search(r"(\d+)%.*?;\s*(\w[\w\s]*);", r.stdout)
        if m:
            return f"{m.group(1)}%, {m.group(2).strip()}."
        return r.stdout.strip()[:120]
    except Exception as e:
        return f"Couldn't read the battery: {e}"


if __name__ == "__main__":
    print("front app :", front_app())
    print("battery   :", battery())
    print("wifi      :", wifi())
    print("clipboard :", clipboard_read(80))
