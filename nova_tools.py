"""
nova_tools.py — the things Nova can actually do.

This replaces v1's command router. That router was a chain of substring
checks, so it only fired on phrasings written in advance: "what's on my
calendar" worked, "am I free Thursday" did not. Here each capability is
declared once with a description, and the model picks. New phrasings cost
nothing; new capabilities cost one entry.

Every tool returns a short plain-English string, because that string is fed
straight back to the model as the tool result.
"""

from __future__ import annotations

import json
import os
import subprocess
import webbrowser
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import memory
from providers import ToolSpec

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TASKS_FILE = os.path.join(BASE_DIR, "nova_tasks.json")
LOCAL_TZ = ZoneInfo(os.getenv("NOVA_TIMEZONE", "America/Los_Angeles"))

APPS = {
    "chrome": "Google Chrome", "google chrome": "Google Chrome",
    "vs code": "Visual Studio Code", "visual studio code": "Visual Studio Code",
    "code": "Visual Studio Code", "spotify": "Spotify", "notes": "Notes",
    "terminal": "Terminal", "safari": "Safari", "finder": "Finder",
    "mail": "Mail", "messages": "Messages", "calendar": "Calendar",
}

SITES = {
    "github": "https://github.com", "youtube": "https://youtube.com",
    "google": "https://google.com", "gmail": "https://mail.google.com",
    "linkedin": "https://linkedin.com", "canvas": "https://canvas.uw.edu",
    "drive": "https://drive.google.com", "calendar": "https://calendar.google.com",
}


# ── tasks (small local store) ─────────────────────────────────────────────

def _load_tasks() -> list[dict]:
    if not os.path.exists(TASKS_FILE):
        return []
    try:
        with open(TASKS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _save_tasks(items: list[dict]) -> None:
    tmp = TASKS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2, ensure_ascii=False)
    os.replace(tmp, TASKS_FILE)


# ── tool implementations ──────────────────────────────────────────────────

def t_get_datetime(**_) -> str:
    now = datetime.now(LOCAL_TZ)
    return now.strftime("It is %-I:%M %p on %A, %B %-d, %Y.")


def t_read_calendar(day: str = "today", **_) -> str:
    try:
        from calendar_service import list_events_for_day, format_events_for_speech

        events = list_events_for_day(day)
        return format_events_for_speech(events, day)
    except FileNotFoundError:
        return "Calendar is not authorised yet — credentials.json is missing."
    except Exception as e:
        return f"Could not read the calendar: {e}"


def t_create_event(title: str, start: str, duration_minutes: int = 60, **_) -> str:
    try:
        from calendar_service import create_calendar_event, parse_event_request

        parsed = parse_event_request(f"{title} at {start}")
        if not parsed:
            return "I could not understand that time. Try '5 PM' or 'tomorrow at 3'."
        end = parsed["start"] + timedelta(minutes=int(duration_minutes))
        create_calendar_event(parsed["title"] or title, parsed["start"], end)
        return f"Added '{title}' at {parsed['start'].strftime('%-I:%M %p on %A')}."
    except FileNotFoundError:
        return "Calendar is not authorised yet — credentials.json is missing."
    except Exception as e:
        return f"Could not create the event: {e}"


def t_open_app(name: str, **_) -> str:
    """
    Any app, not the ones we happened to list. The old APPS dict went stale
    the moment anything new was installed — and "I can't open that" for an
    app sitting in /Applications is a silly failure.
    """
    try:
        import computer

        return computer.open_app(APPS.get(name.lower().strip(), name))
    except Exception as e:
        return f"Could not open {name}: {e}"


def t_open_website(site: str, **_) -> str:
    key = site.lower().strip()
    url = SITES.get(key) or (site if site.startswith("http") else f"https://{site}")
    webbrowser.open(url)
    return f"Opened {url}."


def t_remember(key: str, value: str, **_) -> str:
    memory.remember(key, value, source="user")
    return f"Noted: {key} is {value}."


def t_recall(key: str, **_) -> str:
    v = memory.recall(key)
    return f"{key}: {v}" if v else f"I have nothing recorded for '{key}'."


def t_propose_memory(key: str, value: str, reason: str = "", **_) -> str:
    old = memory.recall(key)
    memory.propose(key, value, reason)
    return (
        f"Queued for your confirmation: {key} would change from "
        f"'{old}' to '{value}'. Ask me to confirm it."
    )


def t_forget(key: str, **_) -> str:
    return f"Forgot {key}." if memory.forget(key) else f"Nothing recorded for '{key}'."


def t_add_task(title: str, due: str = "", **_) -> str:
    items = _load_tasks()
    items.append({
        "title": title, "due": due, "done": False,
        "created": datetime.now(LOCAL_TZ).isoformat(timespec="seconds"),
    })
    _save_tasks(items)
    return f"Added task: {title}" + (f" (due {due})" if due else "")


def t_list_tasks(**_) -> str:
    open_items = [t for t in _load_tasks() if not t["done"]]
    if not open_items:
        return "Nothing open."
    return "Open tasks: " + "; ".join(
        t["title"] + (f" (due {t['due']})" if t.get("due") else "") for t in open_items
    )


def t_log_application(company: str, role: str = "", location: str = "",
                      link: str = "", notes: str = "", **_) -> str:
    try:
        import sheets_service

        return sheets_service.add_application(
            company=company, role=role, location=location, link=link, notes=notes)
    except Exception as e:
        return f"Could not write to your tracker: {e}"


def t_list_applications(limit: int = 10, **_) -> str:
    try:
        import sheets_service

        apps = sheets_service.list_applications(int(limit))
        if not apps:
            return "No applications logged yet."
        return "; ".join(
            f"{a.get('company','?')} ({a.get('status') or 'applied'})" for a in apps)
    except Exception as e:
        return f"Could not read your tracker: {e}"


def t_stale_applications(days: int = 7, **_) -> str:
    try:
        import sheets_service

        stale = sheets_service.stale_applications(int(days))
        if not stale:
            return f"Nothing has been waiting more than {days} days."
        return "; ".join(
            f"{a.get('company','?')} ({a['days_ago']}d)" for a in stale[:10])
    except Exception as e:
        return f"Could not check your tracker: {e}"


def t_search_email(query: str, limit: int = 8, **_) -> str:
    try:
        import gmail_service

        return gmail_service.summarise(gmail_service.search(query, int(limit)))
    except Exception as e:
        return f"Could not search email: {e}"


def t_job_email(days: int = 14, **_) -> str:
    try:
        import gmail_service

        return gmail_service.summarise(gmail_service.job_replies(int(days)))
    except Exception as e:
        return f"Could not check email: {e}"


def t_draft_email(to: str, subject: str, body: str, **_) -> str:
    try:
        import gmail_service

        return gmail_service.create_draft(to=to, subject=subject, body=body)
    except Exception as e:
        return f"Could not create the draft: {e}"


def t_weather(**_) -> str:
    try:
        import weather

        return weather.summary()
    except Exception as e:
        return f"Could not get the weather: {e}"


def t_battery(**_) -> str:
    try:
        import devices

        return devices.summary()
    except Exception as e:
        return f"Could not read device battery: {e}"


def t_finance(**_) -> str:
    try:
        import finance

        return finance.summary()
    except Exception as e:
        return f"Could not read finances: {e}"


def t_subscriptions(**_) -> str:
    try:
        import finance

        subs = finance.subscriptions(finance.load())
        if not subs:
            return "No recurring subscriptions detected yet."
        total = sum(s["monthly_equiv"] for s in subs)
        listed = "; ".join(
            f"{s['merchant']} ${s['amount']:.2f}/{s['period']}" for s in subs[:12])
        return f"{len(subs)} subscriptions, ${total:.0f}/month: {listed}"
    except Exception as e:
        return f"Could not check subscriptions: {e}"


def t_spending(category: str = "", **_) -> str:
    try:
        import finance

        m = finance.month_summary(finance.load())
        if category:
            amt = m["by_category"].get(category.lower(), 0)
            return f"${amt:,.2f} on {category} this month."
        top = list(m["by_category"].items())[:6]
        line = ", ".join(f"{k} ${v:,.0f}" for k, v in top)
        out = f"${m['spent']:,.0f} spent this month: {line}."
        if "budget" in m:
            out += (f" That is {m['budget_used_pct']}% of budget; "
                    f"${m['daily_allowance']:,.0f}/day left for "
                    f"{m['days_left']} days.")
        return out
    except Exception as e:
        return f"Could not read spending: {e}"


def t_savings_goal(**_) -> str:
    try:
        import finance

        g = finance.savings_goal()
        if not g:
            return "No savings goal set."
        return (f"{g['name']}: ${g['saved']:,.0f} of ${g['target']:,.0f} "
                f"({g['pct']}%). ${g['monthly_needed']:,.0f}/month for the "
                f"next {g['days_left']} days to make it.")
    except Exception as e:
        return f"Could not read the goal: {e}"


def t_send_message(to: str, text: str, **_) -> str:
    try:
        import phone

        return phone.send_message(to, text)
    except Exception as e:
        return f"Could not send: {e}"


def t_phone_open(what: str, **_) -> str:
    try:
        import phone

        return phone.open_on_phone(what)
    except Exception as e:
        return f"Could not reach your phone: {e}"


def t_phone_notify(title: str, message: str = "", **_) -> str:
    try:
        import phone

        return phone.push(title, message)
    except Exception as e:
        return f"Could not push: {e}"


def t_complete_task(title: str, **_) -> str:
    """
    Mark a task done. Understands "all".

    Without the bulk case, "clear my tasks" had nowhere to go: the model
    invented a task literally called "all tasks", got "no match", and tried
    the same thing until it ran out of turns. Not the model being stupid —
    it was asked to do something the tool could not express.
    """
    items = _load_tasks()
    want = (title or "").lower().strip()

    if want in ("all", "all tasks", "everything", "every task", "*"):
        opened = [t for t in items if not t["done"]]
        if not opened:
            return "Nothing was open."
        for t in opened:
            t["done"] = True
        _save_tasks(items)
        names = ", ".join(t["title"] for t in opened[:4])
        more = f" and {len(opened) - 4} more" if len(opened) > 4 else ""
        return f"Marked {len(opened)} done: {names}{more}."

    matches = [t for t in items if not t["done"] and want in t["title"].lower()]
    if not matches:
        opened = [t["title"] for t in items if not t["done"]]
        if not opened:
            return "There are no open tasks."
        # Say what IS open, so the next attempt can be right rather than a
        # repeat of the same guess.
        return (f"No open task matching '{title}'. Open right now: "
                f"{'; '.join(opened)}")

    if len(matches) > 1:
        return (f"'{title}' matches {len(matches)} tasks: "
                f"{'; '.join(t['title'] for t in matches)}. Which one?")

    matches[0]["done"] = True
    _save_tasks(items)
    return f"Done: {matches[0]['title']}"


def t_remove_task(title: str, **_) -> str:
    """Delete outright rather than mark done — for things added by mistake."""
    items = _load_tasks()
    want = (title or "").lower().strip()

    if want in ("all", "all tasks", "everything", "every task", "*"):
        n = len(items)
        if not n:
            return "The list was already empty."
        _save_tasks([])
        return f"Cleared all {n} tasks."

    keep = [t for t in items if want not in t["title"].lower()]
    gone = len(items) - len(keep)
    if not gone:
        return f"Nothing matching '{title}'."
    _save_tasks(keep)
    return f"Removed {gone} task{'s' if gone > 1 else ''}."


def _computer(fn, *a, **kw) -> str:
    """Shared wrapper — a refusal is an answer, not a crash."""
    try:
        import computer

        return getattr(computer, fn)(*a, **kw)
    except Exception as e:
        # computer.Refused carries a message written to be read aloud.
        return str(e) if e.__class__.__name__ == "Refused" else f"Couldn't: {e}"


def t_make_folder(path: str, **_) -> str:
    return _computer("make_dir", path)


def t_write_file(path: str, content: str, overwrite: bool = False, **_) -> str:
    return _computer("write_file", path, content, overwrite=bool(overwrite))


def t_read_file(path: str, **_) -> str:
    return _computer("read_file", path)


def t_list_folder(path: str = ".", **_) -> str:
    return _computer("list_dir", path)


def t_run_command(command: str, cwd: str = "", **_) -> str:
    return _computer("run_command", command, cwd=cwd)


def t_open_in_editor(path: str, **_) -> str:
    return _computer("open_in_editor", path)


def t_trash_file(path: str, **_) -> str:
    return _computer("trash", path)


def t_play(query: str = "", service: str = "", **_) -> str:
    try:
        import media

        return media.play(query, service)
    except Exception as e:
        return f"Couldn't play that: {e}"


def t_control_mac(script: str, what: str = "", **_) -> str:
    """
    The general case: drive any scriptable Mac app.

    `what` is a plain-English summary shown in the confirmation, because
    approving a block of AppleScript you have to parse yourself is not
    meaningful consent.
    """
    try:
        import applescript

        return applescript.run(script)
    except Exception as e:
        return str(e) if e.__class__.__name__ == "Refused" else f"Couldn't: {e}"


def t_what_can_you_control(**_) -> str:
    try:
        import applescript

        return applescript.can_control()
    except Exception as e:
        return f"Couldn't check: {e}"


def t_close(target: str = "", **_) -> str:
    """Close a tab, quit an app, or stop playback — whatever 'close' meant."""
    try:
        import media

        t = (target or "").lower().strip()
        if not t or t in ("this", "that", "it"):
            return media.stop_everything()
        if any(w in t for w in ("youtube", "video", "tab", "browser")):
            return media.close_video_tab()
        if t in ("everything", "all", "music", "sound", "audio"):
            return media.stop_everything()
        return media.quit_app(target)
    except Exception as e:
        return f"Couldn't close that: {e}"


def t_playback(action: str, **_) -> str:
    try:
        import media

        a = action.lower().strip()
        if a in ("stop", "silence", "quiet", "shut up", "mute everything"):
            return media.stop_everything()
        if a in ("pause",):
            return media.transport("pause")
        if a in ("play", "resume"):
            return media.transport("play")
        if a in ("toggle", "playpause"):
            return media.transport("playpause")
        if a in ("next", "skip", "forward"):
            return media.transport("next")
        if a in ("previous", "back", "last", "restart"):
            return media.transport("previous")
        if a in ("skip ahead", "forward 15", "ahead"):
            return media.browser_playback("forward")
        if a in ("rewind", "back 15", "go back"):
            return media.browser_playback("back")
        if a in ("what", "now playing", "whats playing", "what's playing"):
            native = media.spotify_now()
            if native and "isn't running" not in native and native != "Nothing playing.":
                return native
            return media.browser_playback("what")
        return f"Don't know how to '{action}'."
    except Exception as e:
        return f"Couldn't: {e}"


def t_volume(level: str = "", **_) -> str:
    try:
        import media

        if not str(level).strip():
            return media.volume(None)
        return media.volume(int(float(level)))
    except Exception as e:
        return f"Couldn't set the volume: {e}"


def _mod(name: str, fn: str, *a, **kw) -> str:
    try:
        m = __import__(name)
        return getattr(m, fn)(*a, **kw)
    except Exception as e:
        return f"Couldn't: {e}"


def t_read_screen(**_) -> str:
    return _mod("screen", "read_text")


def t_look_at_screen(question: str = "", **_) -> str:
    return _mod("screen", "describe", question)


def t_clipboard(text: str = "", **_) -> str:
    if text.strip():
        return _mod("system_control", "clipboard_write", text)
    return _mod("system_control", "clipboard_read")


def t_move_window(app: str, where: str, **_) -> str:
    return _mod("system_control", "move_window", app, where)


def t_system(setting: str, state: str = "", **_) -> str:
    s = setting.lower().strip()
    on = state.lower().strip() in ("on", "true", "yes", "enable", "1")
    off = state.lower().strip() in ("off", "false", "no", "disable", "0")
    val = True if on else (False if off else None)

    if "disturb" in s or "focus" in s or "dnd" in s:
        return _mod("system_control", "do_not_disturb", val if val is not None else True)
    if "wifi" in s or "wi-fi" in s:
        return _mod("system_control", "wifi", val)
    if "bluetooth" in s:
        return _mod("system_control", "bluetooth", val)
    if "lock" in s or "screensaver" in s or "sleep" in s:
        return _mod("system_control", "sleep_screen")
    if "battery" in s:
        return _mod("system_control", "battery")
    return f"I don't control '{setting}'."


def t_where_am_i(**_) -> str:
    try:
        import location

        if not location.known():
            # Phrased so a model cannot turn it into a confident claim.
            return ("I don't know where you are. " + location.describe())
        return f"You're in {location.describe()}."
    except Exception as e:
        return f"Could not work out where you are: {e}"


def t_find_contact(name: str, **_) -> str:
    try:
        import contacts_service

        phone, note = contacts_service.phone_for(name)
        if phone:
            return f"{note}: {phone}"
        # note already explains why — no match, no number, or ambiguous.
        return note
    except Exception as e:
        return f"Could not search contacts: {e}"


def t_phone_task(title: str, due: str = "", **_) -> str:
    try:
        import tasks_service

        when = None
        if due:
            from calendar_service import get_day_date

            d = get_day_date(due)
            when = datetime(d.year, d.month, d.day)
        return tasks_service.add(title, due=when)
    except Exception as e:
        return f"Could not add it to your phone's tasks: {e}"


def t_leave_by(destination: str = "", **_) -> str:
    """
    When to leave, using live traffic.

    Falls back to a straight-line estimate when there is no Maps key, because
    "roughly 25 minutes away" is still useful and needing an API key to answer
    at all would make this dead weight for most setups.
    """
    try:
        import directions
    except Exception as e:
        return f"Travel times are not set up: {e}"

    return directions.leave_by(destination or None)


# ── registry ──────────────────────────────────────────────────────────────

_S = lambda d: {"type": "string", "description": d}          # noqa: E731

REGISTRY: dict[str, dict] = {
    "get_datetime": {
        "fn": t_get_datetime,
        "spec": ToolSpec("get_datetime", "Get the current local date and time."),
    },
    "read_calendar": {
        "fn": t_read_calendar,
        "spec": ToolSpec(
            "read_calendar",
            "Read calendar events. Use for any question about the schedule, "
            "availability, or what is coming up.",
            {"day": _S("'today' or 'tomorrow'")},
        ),
    },
    "create_event": {
        "fn": t_create_event,
        "spec": ToolSpec(
            "create_event",
            "Add an event to the calendar.",
            {
                "title": _S("What the event is"),
                "start": _S("Start time, e.g. '5 PM' or 'tomorrow at 3'"),
                "duration_minutes": {"type": "integer", "description": "Length, default 60"},
            },
            ["title", "start"],
        ),
    },
    "open_app": {
        "fn": t_open_app,
        "spec": ToolSpec(
            "open_app",
            "Open ANY application installed on the Mac — not a fixed list. "
            "Partial names work: 'code', 'activity monitor', 'spotify'.",
            {"name": _S("App name or part of it")}, ["name"]),
    },
    "trash_file": {
        "fn": t_trash_file,
        "spec": ToolSpec(
            "trash_file",
            "Move a file or folder to the Trash. Recoverable — it is NOT a "
            "permanent delete. Say what you are about to bin before doing it.",
            {"path": _S("What to move to the Trash")}, ["path"]),
    },
    "play": {
        "fn": t_play,
        "spec": ToolSpec(
            "play",
            "Play music or open a video. Spotify and Apple Music can play a "
            "specific track; YouTube can only be opened to a search.",
            {"query": _S("What to play, e.g. 'radiohead' or 'lofi beats'"),
             "service": _S("Optional: spotify, music, youtube")}),
    },
    "playback": {
        "fn": t_playback,
        "spec": ToolSpec(
            "playback",
            "Control whatever is currently playing, in ANY app — Music, "
            "Spotify, or a video in the browser. Acts on what is genuinely "
            "playing, not just what happens to be open.",
            {"action": _S("pause, play, stop, next, previous, or 'what' "
                          "to hear what is playing")}, ["action"]),
    },
    "control_mac": {
        "fn": t_control_mac,
        "spec": ToolSpec(
            "control_mac",
            "Drive ANY Mac app with AppleScript — Notes, Reminders, Mail, "
            "Finder, Photos, Safari, Preview, Keynote, or via System Events "
            "anything with a window, menu or button. Use this when no other "
            "tool fits. Write correct AppleScript; prefer a specific tool "
            "when one exists (playback, move_window, write_file). Always set "
            "`what` to a plain sentence describing the effect.",
            {"script": _S("The AppleScript to run"),
             "what": _S("Plain-English description of what it will do")},
            ["script"]),
    },
    "what_can_you_control": {
        "fn": t_what_can_you_control,
        "spec": ToolSpec("what_can_you_control",
                         "List which Mac apps Cass can drive."),
    },
    "close": {
        "fn": t_close,
        "spec": ToolSpec(
            "close",
            "Close or quit something: a YouTube tab, an app, or all audio. "
            "'close youtube' shuts the tab; 'close spotify' quits the app; "
            "'close' or 'stop everything' silences whatever is playing.",
            {"target": _S("youtube, an app name, or empty to stop all sound")}),
    },
    "volume": {
        "fn": t_volume,
        "spec": ToolSpec("volume", "Read or set the system volume.",
                         {"level": _S("0-100, or leave empty to read it")}),
    },
    "open_website": {
        "fn": t_open_website,
        "spec": ToolSpec("open_website", "Open a website in the browser.",
                         {"site": _S("Shortcut like 'github' or a full URL")}, ["site"]),
    },
    "remember": {
        "fn": t_remember,
        "spec": ToolSpec(
            "remember",
            "Store a fact the user stated directly about themselves, their "
            "preferences, people, or routines.",
            {"key": _S("Short label, e.g. 'gym'"), "value": _S("The fact")},
            ["key", "value"],
        ),
    },
    "recall": {
        "fn": t_recall,
        "spec": ToolSpec("recall", "Look up a stored fact by its label.",
                         {"key": _S("The label to look up")}, ["key"]),
    },
    "propose_memory_update": {
        "fn": t_propose_memory,
        "spec": ToolSpec(
            "propose_memory_update",
            "Use when you INFER a change rather than being told it — the user "
            "must confirm before it is saved. Never use 'remember' for guesses.",
            {"key": _S("Label"), "value": _S("New value"),
             "reason": _S("Why you think this changed")},
            ["key", "value"],
        ),
    },
    "forget": {
        "fn": t_forget,
        "spec": ToolSpec("forget", "Stop treating a stored fact as current.",
                         {"key": _S("The label to forget")}, ["key"]),
    },
    "add_task": {
        "fn": t_add_task,
        "spec": ToolSpec("add_task", "Add a task or reminder.",
                         {"title": _S("The task"), "due": _S("When, optional")}, ["title"]),
    },
    "list_tasks": {
        "fn": t_list_tasks,
        "spec": ToolSpec("list_tasks", "List open tasks."),
    },
    "remove_task": {
        "fn": t_remove_task,
        "spec": ToolSpec(
            "remove_task",
            "Delete a task from the list entirely. Pass 'all' to clear the "
            "whole list. Use for things added by mistake; use complete_task "
            "for things actually finished.",
            {"title": _S("Task title, part of it, or 'all'")}, ["title"]),
    },
    "complete_task": {
        "fn": t_complete_task,
        "spec": ToolSpec("complete_task",
                         "Mark a task done. Pass 'all' to complete every open task.",
                         {"title": _S("Task to complete")}, ["title"]),
    },

    "weather": {
        "fn": t_weather,
        "spec": ToolSpec("weather",
                         "Current conditions and today's forecast for where the user is."),
    },
    "device_battery": {
        "fn": t_battery,
        "spec": ToolSpec(
            "device_battery",
            "Battery level and last check-in for the user's Mac, iPhone and any "
            "other reporting device. Use for 'how's my battery' or 'is my phone "
            "charged'.",
        ),
    },

    # ── phone ─────────────────────────────────────────────────────────────
    "send_message": {
        "fn": t_send_message,
        "spec": ToolSpec(
            "send_message",
            "Send an iMessage or SMS through the Mac's Messages app. Always "
            "confirm the wording with the user before sending.",
            {"to": _S("Phone number, email, or contact name"),
             "text": _S("The message")},
            ["to", "text"],
        ),
    },
    "phone_open": {
        "fn": t_phone_open,
        "spec": ToolSpec(
            "phone_open",
            "Ask the user's phone to open an app or link. Sends a notification "
            "they tap — iOS does not allow opening it remotely, so tell them "
            "to check their phone.",
            {"what": _S("youtube, spotify, maps, a URL, or a Shortcut name")},
            ["what"],
        ),
    },
    "phone_notify": {
        "fn": t_phone_notify,
        "spec": ToolSpec(
            "phone_notify",
            "Send a notification to the user's phone. Use for reminders that "
            "should reach them away from the computer.",
            {"title": _S("Short title"), "message": _S("Body text")},
            ["title"],
        ),
    },

    # ── money ─────────────────────────────────────────────────────────────
    "finances": {
        "fn": t_finance,
        "spec": ToolSpec("finances",
                         "Overall financial picture: spending vs budget, "
                         "subscriptions, and savings goal progress."),
    },
    "spending": {
        "fn": t_spending,
        "spec": ToolSpec(
            "spending",
            "This month's spending, by category, with budget pace. Use for "
            "'how much have I spent' or 'how much on groceries'.",
            {"category": _S("Optional: groceries, dining, transport, etc.")},
        ),
    },
    "subscriptions": {
        "fn": t_subscriptions,
        "spec": ToolSpec(
            "subscriptions",
            "Recurring subscriptions detected from transactions, with the "
            "monthly total. Excludes fixed bills like rent.",
        ),
    },
    "savings_goal": {
        "fn": t_savings_goal,
        "spec": ToolSpec("savings_goal",
                         "Progress toward the savings goal and what is needed "
                         "per month to hit it."),
    },

    # ── job tracker (Google Sheets) ───────────────────────────────────────
    "log_application": {
        "fn": t_log_application,
        "spec": ToolSpec(
            "log_application",
            "Add a job application to the tracker spreadsheet. Use whenever "
            "the user says they applied somewhere.",
            {"company": _S("Company name"), "role": _S("Job title"),
             "location": _S("Where the role is"), "link": _S("Job posting URL"),
             "notes": _S("Anything worth remembering")},
            ["company"],
        ),
    },
    "list_applications": {
        "fn": t_list_applications,
        "spec": ToolSpec("list_applications", "List recent job applications.",
                         {"limit": {"type": "integer", "description": "How many"}}),
    },
    "stale_applications": {
        "fn": t_stale_applications,
        "spec": ToolSpec(
            "stale_applications",
            "Find applications with no response after N days — use for "
            "'who hasn't replied' or follow-up questions.",
            {"days": {"type": "integer", "description": "Days, default 7"}},
        ),
    },

    # ── email (read + draft only, never send) ─────────────────────────────
    "search_email": {
        "fn": t_search_email,
        "spec": ToolSpec(
            "search_email",
            "Search Gmail using Gmail query syntax (e.g. 'is:unread', "
            "'newer_than:3d', 'from:someone@x.com', 'subject:interview').",
            {"query": _S("Gmail search query"),
             "limit": {"type": "integer", "description": "Max results"}},
            ["query"],
        ),
    },
    "job_email": {
        "fn": t_job_email,
        "spec": ToolSpec(
            "job_email",
            "Check recent email about job applications, interviews and recruiters.",
            {"days": {"type": "integer", "description": "How far back, default 14"}},
        ),
    },
    "draft_email": {
        "fn": t_draft_email,
        "spec": ToolSpec(
            "draft_email",
            "Write an email into the Drafts folder for the user to review. "
            "This NEVER sends — always tell them it is waiting in Drafts.",
            {"to": _S("Recipient address"), "subject": _S("Subject line"),
             "body": _S("Full body text")},
            ["to", "subject", "body"],
        ),
    },
    "find_contact": {
        "fn": t_find_contact,
        "spec": ToolSpec(
            "find_contact",
            "Look up someone's phone number or email from Google Contacts. "
            "Use BEFORE send_message when you only have a name.",
            {"name": _S("Name or nickname, e.g. 'mum' or 'Sam'")},
            ["name"],
        ),
    },
    "phone_task": {
        "fn": t_phone_task,
        "spec": ToolSpec(
            "phone_task",
            "Add a task to Google Tasks, which syncs to Reminders on the "
            "user's phone. Use when they want it on their phone, not just here.",
            {"title": _S("What the task is"),
             "due": _S("Optional day, e.g. 'tomorrow' or 'Friday'")},
            ["title"],
        ),
    },
    "leave_by": {
        "fn": t_leave_by,
        "spec": ToolSpec(
            "leave_by",
            "When to leave for the next event that has a location, accounting "
            "for live traffic. Use for 'when do I need to leave' or 'how long "
            "to get there'.",
            {"destination": _S("Optional. Defaults to the next event's location.")},
        ),
    },
    "make_folder": {
        "fn": t_make_folder,
        "spec": ToolSpec(
            "make_folder", "Create a folder (and any parents).",
            {"path": _S("Folder path, relative to the workspace")}, ["path"]),
    },
    "write_file": {
        "fn": t_write_file,
        "spec": ToolSpec(
            "write_file",
            "Create or replace a file with the given content. Use for writing "
            "code, notes, configs. Set overwrite only if replacing on purpose.",
            {"path": _S("File path"), "content": _S("Full file contents"),
             "overwrite": {"type": "boolean",
                           "description": "Replace an existing file"}},
            ["path", "content"]),
    },
    "read_file": {
        "fn": t_read_file,
        "spec": ToolSpec("read_file", "Read a file's contents.",
                         {"path": _S("File path")}, ["path"]),
    },
    "list_folder": {
        "fn": t_list_folder,
        "spec": ToolSpec("list_folder", "List what is in a folder.",
                         {"path": _S("Folder path, defaults to workspace")}),
    },
    "run_command": {
        "fn": t_run_command,
        "spec": ToolSpec(
            "run_command",
            "Run a shell command in the workspace — git, npm, python, tests, "
            "builds. Destructive and privilege-escalating commands are "
            "refused. Say what you are about to run before running it.",
            {"command": _S("The shell command"),
             "cwd": _S("Optional folder to run it in")},
            ["command"]),
    },
    "open_in_editor": {
        "fn": t_open_in_editor,
        "spec": ToolSpec("open_in_editor",
                         "Open a file or folder in VS Code.",
                         {"path": _S("What to open")}, ["path"]),
    },
    "read_screen": {
        "fn": t_read_screen,
        "spec": ToolSpec(
            "read_screen",
            "Read the text currently on the user's screen — errors, code, "
            "forms, anything visible. On-device, free, nothing transmitted. "
            "Use this when they say 'this error', 'what does this say', or "
            "refer to something on screen.",
        ),
    },
    "look_at_screen": {
        "fn": t_look_at_screen,
        "spec": ToolSpec(
            "look_at_screen",
            "Send a screenshot to a vision model to understand layout, "
            "diagrams or images. Costs tokens and TRANSMITS the image — "
            "prefer read_screen unless the answer needs more than the text.",
            {"question": _S("What to ask about the screen")},
        ),
    },
    "clipboard": {
        "fn": t_clipboard,
        "spec": ToolSpec(
            "clipboard",
            "Read what is on the clipboard, or put something on it.",
            {"text": _S("Leave empty to read; provide text to copy")},
        ),
    },
    "move_window": {
        "fn": t_move_window,
        "spec": ToolSpec(
            "move_window",
            "Move a REAL, currently-open application's window. Call once per "
            "app. The app must be something actually running — 'Chrome', "
            "'VS Code', 'Spotify'. 'this' means the browser Cass is shown in. "
            "Never invent an app name; if unsure which app they mean, ask.",
            {"app": _S("A real running app: Chrome, VS Code, Spotify, Terminal"),
             "where": _S("left, right, top, bottom, full, or 'top left' etc")},
            ["app", "where"]),
    },
    "system": {
        "fn": t_system,
        "spec": ToolSpec(
            "system",
            "Control Mac settings: do not disturb, wifi, bluetooth, lock the "
            "screen, battery level.",
            {"setting": _S("do not disturb, wifi, bluetooth, lock, battery"),
             "state": _S("on or off; omit to read the current state")},
            ["setting"]),
    },
    "where_am_i": {
        "fn": t_where_am_i,
        "spec": ToolSpec(
            "where_am_i",
            "The user's current location, as specifically as it is known — "
            "often a venue or street address. Use it to ground travel times "
            "and local questions. Do NOT recite the address back unless they "
            "asked where they are or it matters to the answer; knowing where "
            "someone is and announcing it are different things.",
        ),
    },
}


# Tools that drive the physical machine you are sitting at. Running these on
# a headless server would open windows nobody can see, so when Nova is not on
# the Mac they are queued for the agent instead.
LOCAL_ONLY = {"open_app", "open_website"}


def all_specs() -> list[ToolSpec]:
    return [v["spec"] for v in REGISTRY.values()]


def dispatch(name: str, args: dict) -> str:
    entry = REGISTRY.get(name)
    if not entry:
        return f"Unknown tool: {name}"

    if name in LOCAL_ONLY:
        import action_queue

        if action_queue.IS_SERVER:
            action_queue.enqueue(name, args or {})
            target = (args or {}).get("name") or (args or {}).get("site") or ""
            return (
                f"Queued '{name} {target}' — your Mac is not running Nova right "
                "now, so I will do it as soon as it is."
            )

    try:
        return str(entry["fn"](**(args or {})))
    except TypeError as e:
        return f"Bad arguments for {name}: {e}"
    except Exception as e:
        return f"{name} failed: {e}"
