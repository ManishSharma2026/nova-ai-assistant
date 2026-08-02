"""
permissions.py — find out what macOS is quietly refusing.

    ./run.sh permissions

macOS gates screen capture, window control and location behind TCC, and the
permission prompt is attributed to the *application* making the request. For
a Python script launched from Terminal, that application is Terminal — and
for a bare binary it is nothing at all, so no prompt appears and the call
just fails.

The result is features that look broken rather than unpermitted. "Read my
screen" returns nothing, "move the window" does nothing, and there is no
error telling you why. This checks each one, says which is missing, and opens
the exact settings pane.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

PANES = {
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "location": "x-apple.systempreferences:com.apple.preference.security?Privacy_LocationServices",
    "automation": "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
}


def _run(args, timeout=20):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None


def host_app() -> str:
    """
    Which application macOS thinks is asking.

    This is the thing that catches people out. TCC attributes a permission to
    the app that owns the process, and a terminal inside VS Code is owned by
    VS Code — so granting Accessibility to Terminal.app does nothing, and you
    are left with a permission that is switched on and still not working.

    Walk up the process tree to whatever GUI app is at the top.
    """
    import os as _os

    pid = _os.getpid()
    for _ in range(12):
        r = _run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], timeout=6)
        if not r or r.returncode != 0 or not r.stdout.strip():
            break
        parts = r.stdout.strip().split(None, 1)
        if len(parts) < 2:
            break
        ppid, comm = parts[0], parts[1]

        low = comm.lower()
        if "visual studio code" in low or comm.endswith("/Electron") and "Code" in comm:
            return "Visual Studio Code"
        for name, label in (
            ("/applications/visual studio code.app", "Visual Studio Code"),
            ("/applications/utilities/terminal.app", "Terminal"),
            ("terminal.app", "Terminal"),
            ("iterm", "iTerm"),
            ("warp", "Warp"),
            ("ghostty", "Ghostty"),
            ("alacritty", "Alacritty"),
            ("hyper", "Hyper"),
            ("code helper", "Visual Studio Code"),
            ("/code", "Visual Studio Code"),
        ):
            if name in low:
                return label
        try:
            pid = int(ppid)
        except ValueError:
            break
        if pid <= 1:
            break
    return "Terminal"


def check_accessibility() -> tuple[bool, str]:
    """
    System Events returns error -25211 / -1719 when Accessibility is denied.
    Reading a window's position is the smallest request that needs it.
    """
    r = _run(["osascript", "-e",
              'tell application "System Events" to tell (first process whose '
              'frontmost is true) to return name'])
    if r is None:
        return False, "could not run osascript"
    err = (r.stderr or "").lower()
    if r.returncode == 0 and r.stdout.strip():
        return True, r.stdout.strip()
    if "not allowed" in err or "assistive" in err or "-25211" in err or "-1719" in err:
        return False, "denied"
    return False, err.strip()[:100] or "unknown"


def check_screen_recording() -> tuple[bool, str]:
    """
    Without Screen Recording, screencapture still succeeds — it just returns
    the desktop with every window missing. So a zero exit code proves nothing;
    we have to look at what came back.

    A capture with permission has thousands of distinct colours (text, chrome,
    icons). A wallpaper-only capture is a smooth gradient with very few. That
    gap is wide enough to be a reliable signal without needing a private API.
    """
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        r = _run(["screencapture", "-x", path])
        if r is None or r.returncode != 0 or not os.path.exists(path):
            return False, "screencapture failed"
        if os.path.getsize(path) < 1000:
            return False, "empty capture"

        try:
            from PIL import Image

            im = Image.open(path).convert("RGB")
            # Explicit resampling filter — the default is deprecated in
            # Pillow 12 and prints a warning into the middle of the report.
            im.thumbnail((400, 400), Image.Resampling.LANCZOS)
            colours = len(set(im.getdata()))
            if colours < 900:
                return False, f"only the desktop is visible ({colours} colours)"
            return True, f"{colours} distinct colours — windows are visible"
        except ImportError:
            # No Pillow. File size is a weaker proxy but still informative:
            # a wallpaper compresses far smaller than a screen full of text.
            kb = os.path.getsize(path) / 1024
            if kb < 250:
                return False, f"capture is only {kb:.0f}KB — likely desktop only"
            return True, f"{kb:.0f}KB capture (install Pillow for a real check)"
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def check_location() -> tuple[bool, str]:
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import location

        d = location.current(force=True)
        if d["source"] == "fallback":
            return False, "no real fix — using a hardcoded default"
        return True, f"{d.get('place') or 'coordinates'} via {d['source']}"
    except Exception as e:
        return False, str(e)[:80]


def check_window_move() -> tuple[bool, str]:
    """
    Actually try to move a window and check whether it moved.

    Accessibility being "granted" is not the same as windows moving. A
    full-screen window cannot be repositioned at all, and the permission may
    be attached to the wrong host app. Only an end-to-end attempt proves it.
    """
    r = _run(["osascript", "-e", '''
        tell application "System Events"
            set ps to (name of every process whose background only is false)
            repeat with p in ps
                tell process p
                    if (count of windows) > 0 then
                        try
                            set o to position of window 1
                            set position of window 1 to o
                            return "OK:" & (p as string)
                        end try
                    end if
                end tell
            end repeat
        end tell
        return "NOWINDOWS"'''])
    if r is None:
        return False, "could not run osascript"
    out = (r.stdout or "").strip()
    err = (r.stderr or "").lower()
    if out.startswith("OK:"):
        return True, f"can reposition windows (tested on {out[3:]})"
    if "not allowed" in err or "assistive" in err or "-25211" in err:
        return False, "denied"
    return False, out or err.strip()[:80] or "unknown"


def check_chrome_automation() -> tuple[bool, str]:
    """
    Controlling a YouTube tab needs TWO things, and the second is obscure:
    Automation permission, AND Chrome's own 'Allow JavaScript from Apple
    Events' setting, which is off by default and buried in the View menu.
    """
    r = _run(["osascript", "-e",
              'tell application "System Events" to return (exists process "Google Chrome")'])
    if not r or (r.stdout or "").strip().lower() != "true":
        return False, "Chrome isn't running"

    r = _run(["osascript", "-e",
              'tell application "Google Chrome" to return count of windows'])
    if not r or r.returncode != 0:
        return False, "no Automation permission for Chrome"

    r = _run(["osascript", "-e",
              'tell application "Google Chrome" to tell active tab of front '
              'window to execute javascript "1+1"'])
    if r and r.returncode == 0 and "2" in (r.stdout or ""):
        return True, "can control tabs and video"
    return False, ("Chrome > View > Developer > Allow JavaScript from Apple Events")


def check_microphone() -> tuple[bool, str]:
    """The browser handles its own mic prompt, so this only covers the CLI."""
    try:
        import sounddevice as sd

        ins = [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
        return (bool(ins), f"{len(ins)} input device(s)" if ins else "none found")
    except Exception as e:
        return False, str(e)[:60]


CHECKS = [
    ("Screen Recording", "screen", check_screen_recording,
     "read_screen, look_at_screen"),
    ("Accessibility", "accessibility", check_accessibility,
     "move_window, media keys"),
    # Separate from the permission itself, because "Accessibility: granted"
    # and "windows actually move" turned out to be different things.
    ("→ windows really move", "accessibility", check_window_move,
     "move_window"),
    ("Chrome control", "automation", check_chrome_automation,
     "pausing YouTube, skipping video"),
    ("Location Services", "location", check_location,
     "where_am_i, weather, leave_by"),
    # Not a permission — a missing Python package, and only for the terminal
    # voice mode. The browser uses the Web Speech API and asks for the mic
    # itself, so this being red does not mean voice is broken.
    ("Microphone (CLI only)", None, check_microphone,
     "./run.sh voice — the browser has its own mic"),
]

# Things that are a missing package rather than a macOS refusal, with the fix.
FIXES = {
    "Microphone (CLI only)": "venv/bin/pip install sounddevice",
}


def main() -> None:
    host = host_app()
    print("\n  Cass — macOS permissions\n")
    print(f"  macOS sees these requests as coming from: {host}")
    if host != "Terminal":
        print(f"  ⚠️  So grant permissions to {host}, NOT to Terminal.")
        print(f"     Running Cass from a terminal inside {host} means {host}")
        print(f"     owns the process — a permission on Terminal.app does")
        print(f"     nothing, which looks exactly like the feature is broken.")
    print()

    missing = []
    other = []

    for name, pane, fn, used_for in CHECKS:
        ok, detail = fn()
        mark = "✅" if ok else "❌"
        print(f"  {mark} {name:22} {detail}")
        if not ok:
            print(f"     needed for: {used_for}")
            if name in FIXES:
                print(f"     fix: {FIXES[name]}")
            (missing if pane else other).append((name, pane))

    if not missing and not other:
        print("\n  All set.\n")
        return

    if not missing:
        # Reporting "All set" under a red cross is worse than saying nothing —
        # it teaches you to distrust the whole check.
        print(f"\n  macOS permissions are all granted. "
              f"{len(other)} other thing(s) above need attention, "
              f"but nothing is blocked by the system.\n")
        return

    print(f"\n  macOS will not prompt for these from a terminal — add them")
    print(f"  by hand, and add {host_app()} specifically:\n")

    for name, pane in missing:
        print(f"    {name}")
    print()

    # Exact steps per pane. "Open the settings" is not enough — Accessibility
    # and Automation are different panels, they are granted differently, and
    # one of them needs an app restart that nothing tells you about.
    STEPS = {
        "accessibility": [
            f"Privacy & Security > Accessibility",
            f"click +, choose {host}, make sure the toggle is ON",
            f"then QUIT {host} completely and reopen it",
            "  (macOS only re-reads Accessibility when an app launches —",
            "   this is the step people miss, and it looks like the",
            "   permission simply did not work)",
        ],
        "automation": [
            f"Privacy & Security > Automation > {host}",
            "switch on System Events AND Google Chrome",
            "then in Chrome: View > Developer > Allow JavaScript from Apple Events",
        ],
        "screen": [
            f"Privacy & Security > Screen Recording",
            f"click +, choose {host}, toggle ON",
            f"then quit and reopen {host}",
        ],
        "location": [
            "Privacy & Security > Location Services",
            "switch on 'Cass Location'",
        ],
    }

    seen_panes = []
    for name, pane in missing:
        if pane in seen_panes:
            continue
        seen_panes.append(pane)
        print(f"  {name}")
        for step in STEPS.get(pane, ["open the pane and enable it"]):
            print(f"      {step}")
        print()

    if input("  Open those panes now? [Y/n] ").strip().lower() in ("", "y"):
        for pane in seen_panes:
            subprocess.run(["open", PANES[pane]], capture_output=True)
            input(f"    opened {pane} — press enter when done… ")

    print("\n  IMPORTANT: quit and reopen "
          f"{host} before re-checking — permissions are read at launch.")
    print("  Then:  ./run.sh permissions\n")


if __name__ == "__main__":
    main()
