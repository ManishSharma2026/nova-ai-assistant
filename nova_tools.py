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
    app = APPS.get(name.lower().strip(), name)
    try:
        subprocess.run(["open", "-a", app], check=True)
        return f"Opened {app}."
    except Exception:
        return f"Could not open {app}."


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


def t_complete_task(title: str, **_) -> str:
    items = _load_tasks()
    for t in items:
        if not t["done"] and title.lower() in t["title"].lower():
            t["done"] = True
            _save_tasks(items)
            return f"Done: {t['title']}"
    return f"No open task matching '{title}'."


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
        "spec": ToolSpec("open_app", "Open a Mac application.",
                         {"name": _S("App name, e.g. Chrome, Spotify")}, ["name"]),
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
    "complete_task": {
        "fn": t_complete_task,
        "spec": ToolSpec("complete_task", "Mark a task done.",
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
