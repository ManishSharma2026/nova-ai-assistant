"""
media.py — play things, and control what is playing.

Three services, and they are not equally capable. Worth knowing which is
which, because the difference decides what "play X" can actually mean:

  SPOTIFY   Real AppleScript control. Cass can search, play a specific
            track, skip, and read back what is playing. Genuinely "play
            Radiohead" -> Radiohead plays.

  MUSIC     Same, for Apple Music / your local library.

  YOUTUBE   No AppleScript, no local API. The most we can do is open a
            search page — you still click the video. Anything claiming
            otherwise is driving the browser by screen-scraping, which
            breaks whenever YouTube changes a class name.

System-wide play/pause/skip work regardless of app, because they are the
same media keys your keyboard sends.
"""

from __future__ import annotations

import subprocess
import urllib.parse


def _osa(script: str, timeout: int = 15) -> tuple[bool, str]:
    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout or r.stderr or "").strip()
    except Exception as e:
        return False, str(e)


def _running(app: str) -> bool:
    ok, out = _osa(f'tell application "System Events" to return '
                   f'(exists process "{app}")')
    return ok and out.strip().lower() == "true"


# ── Spotify ───────────────────────────────────────────────────────────────

def spotify_play(query: str = "") -> str:
    if not query:
        ok, _ = _osa('tell application "Spotify" to play')
        return "Playing." if ok else "Couldn't reach Spotify."

    # Spotify's URI scheme opens a search; playing the first result needs the
    # app to be frontmost briefly. Not elegant, but it is the only path that
    # does not involve scraping the web player.
    q = urllib.parse.quote(query)
    ok, err = _osa(f'open location "spotify:search:{q}"')
    if not ok:
        return f"Couldn't search Spotify: {err[:80]}"
    return (f"Searching Spotify for {query}. Say play to start the top "
            f"result, or pick one yourself.")


def spotify_now() -> str:
    if not _running("Spotify"):
        return "Spotify isn't running."
    ok, out = _osa('tell application "Spotify" to '
                   'return name of current track & " — " & artist of current track')
    return out if ok and out else "Nothing playing."


# ── Apple Music ───────────────────────────────────────────────────────────

def music_play(query: str = "") -> str:
    if not query:
        ok, _ = _osa('tell application "Music" to play')
        return "Playing." if ok else "Couldn't reach Music."

    esc = query.replace('"', '\\"')
    ok, err = _osa(f'''
        tell application "Music"
            activate
            set results to (every track of library playlist 1 whose name contains "{esc}" or artist contains "{esc}")
            if (count of results) > 0 then
                play item 1 of results
                return (name of item 1 of results) & " — " & (artist of item 1 of results)
            else
                return "NOTFOUND"
            end if
        end tell''')
    if ok and err and err != "NOTFOUND":
        return f"Playing {err}."
    return f"Nothing in your library matching '{query}'."


# ── YouTube ───────────────────────────────────────────────────────────────

def _youtube_first_id(query: str) -> tuple[str, str]:
    """
    Find the top video for a search. Returns (video_id, title) or ("", "").

    Two routes, and the order matters:

      1. YouTube Data API, if YOUTUBE_API_KEY is set. Official, stable,
         10,000 quota units a day — a search costs 100, so ~100 searches
         daily, free. This is the one that keeps working.

      2. Parsing the search page for the first "videoId". No key needed and
         it works today, but it is scraping: YouTube can change that markup
         whenever they like and it will quietly stop finding anything.

    I dismissed this as impossible earlier. It is not — I was thinking of
    driving the browser by clicking, which genuinely is too brittle to ship.
    Resolving an ID and opening it directly is a different thing.
    """
    import os

    key = os.getenv("YOUTUBE_API_KEY", "")
    if key:
        try:
            import requests

            r = requests.get(
                "https://www.googleapis.com/youtube/v3/search",
                params={"part": "snippet", "q": query, "type": "video",
                        "maxResults": 1, "key": key},
                timeout=10)
            r.raise_for_status()
            items = r.json().get("items") or []
            if items:
                return (items[0]["id"]["videoId"],
                        items[0]["snippet"]["title"])
        except Exception:
            pass                      # fall through to scraping

    try:
        import re as _re

        import requests

        r = requests.get(
            "https://www.youtube.com/results",
            params={"search_query": query},
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
            timeout=10)
        r.raise_for_status()
        ids = _re.findall(r'"videoId":"([\w-]{11})"', r.text)
        if ids:
            titles = _re.findall(r'"title":{"runs":\[{"text":"([^"]{1,120})"', r.text)
            return ids[0], (titles[0] if titles else "")
    except Exception:
        pass

    return "", ""


def youtube(query: str, search_only: bool = False) -> str:
    """Open a specific video when we can resolve one; otherwise the search."""
    if not search_only:
        vid, title = _youtube_first_id(query)
        if vid:
            url = f"https://www.youtube.com/watch?v={vid}"
            try:
                subprocess.run(["open", url], check=True,
                               capture_output=True, timeout=15)
                return f"Playing {title or query} on YouTube." if title \
                    else f"Playing the top result for {query}."
            except Exception as e:
                return f"Couldn't open YouTube: {e}"

    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    try:
        subprocess.run(["open", url], check=True, capture_output=True, timeout=15)
        return f"Opened YouTube search for {query} — couldn't pick a video for you."
    except Exception as e:
        return f"Couldn't open YouTube: {e}"


# ── browser playback ──────────────────────────────────────────────────────
#
# The media keys do NOT reach a browser tab. AppleScript's `key code` sends
# an ordinary keyboard event; real media keys are HID events at a lower level,
# which is why "pause" worked for Spotify and did nothing to YouTube.
#
# Talking to Chrome directly does work — you get proper control over the
# actual <video> element: pause, skip, seek, volume, and what is playing.
#
# It needs one setting turned on, once:
#     Chrome > View > Developer > Allow JavaScript from Apple Events

_BROWSERS = ("Google Chrome", "Brave Browser", "Microsoft Edge", "Arc")


def _browser_with_video() -> tuple[str, int, int] | None:
    """Find a browser tab that has a video in it. Returns (app, window, tab)."""
    for app in _BROWSERS:
        if not _running(app):
            continue
        ok, out = _osa(f'''
            tell application "{app}"
                set w to 0
                repeat with win in windows
                    set w to w + 1
                    set t to 0
                    repeat with tb in tabs of win
                        set t to t + 1
                        set u to URL of tb
                        if u contains "youtube.com/watch" or u contains "vimeo" ¬
                           or u contains "netflix" or u contains "twitch" then
                            return (w as string) & "," & (t as string)
                        end if
                    end repeat
                end repeat
            end tell
            return ""''')
        if ok and "," in out:
            w, t = out.split(",")[:2]
            try:
                return app, int(w), int(t)
            except ValueError:
                continue
    return None


def browser_js(js: str) -> tuple[bool, str]:
    """Run JavaScript in the tab that is playing something."""
    hit = _browser_with_video()
    if not hit:
        return False, "no video tab open"
    app, w, t = hit
    esc = js.replace("\\", "\\\\").replace('"', '\\"')
    ok, out = _osa(f'tell application "{app}" to tell tab {t} of window {w} '
                   f'to execute javascript "{esc}"')
    if not ok and ("not allowed" in out.lower() or "javascript" in out.lower()):
        return False, ("Chrome blocks this until you turn it on: "
                       "View > Developer > Allow JavaScript from Apple Events")
    return ok, out


def browser_playback(action: str) -> str:
    js = {
        "playpause": "var v=document.querySelector('video');"
                     "if(v){v.paused?v.play():v.pause();v.paused?'paused':'playing'}else{'novideo'}",
        "pause":     "var v=document.querySelector('video');if(v){v.pause();'paused'}else{'novideo'}",
        "play":      "var v=document.querySelector('video');if(v){v.play();'playing'}else{'novideo'}",
        # YouTube's own next-video button, so it follows the playlist or
        # autoplay queue rather than just reloading.
        "next":      "var b=document.querySelector('.ytp-next-button');"
                     "if(b){b.click();'skipped'}else{'nonext'}",
        "previous":  "var b=document.querySelector('.ytp-prev-button');"
                     "if(b){b.click();'back'}else{window.history.back();'back'}",
        "forward":   "var v=document.querySelector('video');if(v){v.currentTime+=15;'+15s'}",
        "back":      "var v=document.querySelector('video');if(v){v.currentTime-=15;'-15s'}",
        "what":      "document.title.replace(/ - YouTube$/,'')",
    }.get(action)
    if not js:
        return f"Don't know how to '{action}' in the browser."

    ok, out = browser_js(js)
    if not ok:
        return out
    return {"paused": "Paused.", "playing": "Playing.", "skipped": "Skipped.",
            "back": "Back.", "novideo": "No video in that tab.",
            "nonext": "Nothing queued after this."}.get(out.strip(), out.strip() or "Done.")


# ── system-wide transport ─────────────────────────────────────────────────
# These reach Spotify and Music. For a browser tab they do nothing, so
# transport() falls through to browser_playback().

_KEYS = {"playpause": 16, "next": 17, "previous": 18}


def _native_state(app: str) -> str:
    """
    'playing', 'paused', 'stopped' or '' for Music/Spotify.

    `player state as string` is unreliable — on recent macOS it can come back
    as a raw constant. Comparing against the enum inside AppleScript and
    returning our own plain word is the version that actually works, and it
    is why "pause" silently did nothing while Music was playing.
    """
    if not _running(app):
        return ""
    ok, out = _osa(f'''
        tell application "{app}"
            if player state is playing then
                return "playing"
            else if player state is paused then
                return "paused"
            else
                return "stopped"
            end if
        end tell''')
    return out.strip() if ok else ""


def whats_playing() -> list[tuple[str, str, str]]:
    """Everything that could be making noise: (source, state, description)."""
    out = []
    for app in ("Music", "Spotify"):
        st = _native_state(app)
        if st in ("playing", "paused"):
            ok, name = _osa(f'tell application "{app}" to return '
                            f'name of current track & " — " & artist of current track')
            out.append((app, st, name.strip() if ok else ""))

    hit = _browser_with_video()
    if hit:
        app, w, t = hit
        ok, title = _osa(f'tell application "{app}" to return title of tab {t} of window {w}')
        ok2, paused = browser_js("var v=document.querySelector('video');"
                                 "v?(v.paused?'paused':'playing'):'none'")
        out.append((app, paused.strip() if ok2 else "unknown",
                    (title or "").replace(" - YouTube", "").strip()))
    return out


def transport(action: str) -> str:
    """
    Control whatever is ACTUALLY playing.

    The previous version asked Music first and, if Music was merely open,
    handed it the command — so "pause" went to an idle app while YouTube
    carried on. Now we look at what is genuinely playing and act on that,
    and if several things are, we pause all of them, because "pause" while
    two things are making noise means both.
    """
    verbs = {"playpause": "playpause", "next": "next track",
             "previous": "previous track"}

    playing = [(src, st, name) for src, st, name in whats_playing() if st == "playing"]

    if action in ("pause", "playpause") and playing:
        done = []
        for src, _, name in playing:
            if src in ("Music", "Spotify"):
                ok, _ = _osa(f'tell application "{src}" to pause')
                if ok:
                    done.append(name or src)
            else:
                browser_playback("pause")
                done.append(name or "the video")
        if done:
            return "Paused " + (", ".join(done[:2]) if len(done) < 3
                                else f"{len(done)} things") + "."

    if action in ("play", "playpause"):
        # Nothing playing — resume whatever is paused, most recent first.
        for src, st, name in whats_playing():
            if st == "paused":
                if src in ("Music", "Spotify"):
                    ok, _ = _osa(f'tell application "{src}" to play')
                    if ok:
                        return f"Playing {name or src}."
                else:
                    return browser_playback("play")

    if action in verbs:
        for src, st, _ in whats_playing():
            if st == "playing" and src in ("Music", "Spotify"):
                ok, _ = _osa(f'tell application "{src}" to {verbs[action]}')
                if ok:
                    return {"playpause": "Toggled.", "next": "Skipped.",
                            "previous": "Back one."}[action]
        b = browser_playback(action)
        if b and "no video tab" not in b:
            return b

    return "Nothing is playing."


def stop_everything() -> str:
    """Silence. Pauses native players and every video tab."""
    stopped = []
    for app in ("Music", "Spotify"):
        if _native_state(app) == "playing":
            ok, _ = _osa(f'tell application "{app}" to pause')
            if ok:
                stopped.append(app)
    if _browser_with_video():
        browser_playback("pause")
        stopped.append("the browser video")
    return ("Stopped " + ", ".join(stopped) + ".") if stopped else "Nothing was playing."


def close_video_tab() -> str:
    """Close the tab that is playing something — 'close youtube'."""
    hit = _browser_with_video()
    if not hit:
        return "No video tab open."
    app, w, t = hit
    ok, title = _osa(f'tell application "{app}" to return title of tab {t} of window {w}')
    name = (title or "the tab").replace(" - YouTube", "").strip()
    ok2, err = _osa(f'tell application "{app}" to close tab {t} of window {w}')
    return f"Closed {name}." if ok2 else f"Couldn't close it: {err[:70]}"


def quit_app(name: str) -> str:
    """Quit an application by name."""
    try:
        import system_control

        proc = system_control._resolve_process(name)
    except Exception:
        proc = None
    target = proc or name
    ok, err = _osa(f'tell application "{target}" to quit')
    return f"Closed {target}." if ok else f"Couldn't close {target}: {err[:70]}"


def volume(level: int | None = None) -> str:
    if level is None:
        ok, out = _osa("output volume of (get volume settings)")
        return f"Volume is {out}." if ok else "Couldn't read the volume."
    level = max(0, min(100, int(level)))
    ok, _ = _osa(f"set volume output volume {level}")
    return f"Volume {level}." if ok else "Couldn't set the volume."


def play(query: str = "", service: str = "") -> str:
    """
    Play something. Picks a service if you did not name one: whatever is
    already open wins, because that is almost always what you meant.
    """
    s = (service or "").lower()
    if "youtube" in s or "youtube" in query.lower():
        return youtube(query.lower().replace("youtube", "").strip() or query)
    if "spotify" in s:
        return spotify_play(query)
    if "music" in s or "apple" in s:
        return music_play(query)

    if _running("Spotify"):
        return spotify_play(query)
    if _running("Music"):
        return music_play(query)
    return spotify_play(query) if query else transport("playpause")


if __name__ == "__main__":
    import sys

    print(spotify_now())
    if len(sys.argv) > 1:
        print(play(" ".join(sys.argv[1:])))
