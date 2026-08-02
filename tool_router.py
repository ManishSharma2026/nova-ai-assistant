"""
tool_router.py — send only the tools a question could plausibly need.

THE PROBLEM
All 27 tool definitions are serialised into every request: 942 tokens, every
time, whether you asked about your calendar or said hello. Combined with the
system prompt that is ~3,700 tokens per turn, and Groq's free tier allows
about 6,000 tokens a minute. One question a minute before throttling.

THE FIX
Group tools by domain, match the question against those groups, send the
matched groups. "what's on my calendar" needs four tools, not twenty-seven.

WHY THIS IS RULES AND NOT A MODEL
Asking a model which tools to send would cost a round trip to save a round
trip. Keyword matching is free, instant, and inspectable — when it gets
something wrong you can see exactly which word did it and fix that word.

FAILING OPEN, ON PURPOSE
The dangerous failure is excluding a tool that was needed: Cass then cannot
do the thing, and worse, has no idea it was ever possible. Spending 900
tokens is a much cheaper mistake. So anything ambiguous sends everything,
and CORE travels with every request regardless.
"""

from __future__ import annotations

import re

# Tools that come up constantly or cost almost nothing to carry. Always sent,
# so a bare "what time is it" still works even if nothing else matches.
# control_mac rides along with every request. It is the fallback for
# anything the specific tools do not cover, so withholding it means Cass
# says "I can't do that" about things he certainly can.
CORE = ("get_datetime", "recall", "list_tasks", "control_mac")

# domain -> (tools, trigger words)
# Triggers are matched on word boundaries against the lowercased question.
GROUPS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # Its own group so "what time is it" — the single most common question —
    # registers as a real match. Without it, that query hits nothing, and the
    # fail-open rule below would send all 27 tools to answer it.
    "time": (
        ("get_datetime",),
        ("time", "date", "day", "clock", "hour", "o'clock", "now"),
    ),
    "calendar": (
        ("read_calendar", "create_event"),
        # "day" is deliberately in BOTH this group and "time". Groups are not
        # exclusive, and "how's my day looking" is a calendar question that
        # happens to share a word with "what day is it". Costing a few extra
        # tokens on the rare overlap beats missing the calendar entirely.
        ("calendar", "schedule", "agenda", "meeting", "meetings", "event",
         "appointment", "busy", "free", "today", "tomorrow", "week", "day",
         "monday", "tuesday", "wednesday", "thursday", "friday",
         "saturday", "sunday", "morning", "afternoon", "evening", "tonight"),
    ),
    "tasks": (
        ("add_task", "list_tasks", "complete_task", "phone_task"),
        ("task", "tasks", "todo", "todos", "to-do", "remind", "reminder",
         "forgetting", "forget", "done", "finished", "checklist", "list"),
    ),
    "media": (
        ("play", "playback", "volume", "open_app", "close"),
        ("play", "playing", "song", "music", "track", "album", "artist",
         "spotify", "youtube", "video", "watch", "listen", "pause", "skip",
         "next song", "volume", "louder", "quieter", "mute", "turn it up",
         "turn it down", "stop", "silence", "quiet", "shut", "close",
         "itunes", "sound", "audio"),
    ),
    "computer": (
        ("make_folder", "write_file", "read_file", "list_folder",
         "run_command", "open_in_editor", "trash_file", "open_app"),
        ("folder", "folders", "directory", "file", "files", "code", "script",
         "write", "create", "make", "build", "run", "install", "test",
         "tests", "git", "npm", "python", "terminal", "command", "vs code",
         "vscode", "editor", "project", "repo", "readme", "save",
         "delete", "rename", "open", "put", "trash", "bin", "remove"),
    ),
    "screen": (
        ("read_screen", "look_at_screen", "clipboard"),
        ("screen", "screenshot", "this error", "what does this say", "showing",
         "on my screen", "copied", "clipboard", "paste", "highlighted",
         "selected", "this says", "reading", "see this", "look at"),
    ),
    "windows": (
        ("move_window", "system", "open_app"),
        ("window", "windows", "left", "right", "fullscreen", "full screen",
         "maximise", "maximize", "split", "side by side", "arrange",
         "do not disturb", "focus mode", "wifi", "wi-fi", "bluetooth",
         "lock", "screensaver", "brightness"),
    ),
    "location": (
        ("where_am_i", "leave_by"),
        ("where am i", "location", "leave", "leaving", "traffic", "drive",
         "driving", "far", "distance", "commute", "get there", "how long to",
         "directions", "route", "address"),
    ),
    "memory": (
        ("remember", "recall", "propose_memory_update", "forget"),
        ("remember", "recall", "know about me", "my name", "who am i",
         "forget", "memory", "you know", "about me", "yourself"),
    ),
    "apps": (
        ("open_app", "open_website"),
        ("open", "launch", "start", "website", "site", "browser", "chrome",
         "youtube", "spotify", "github", "gmail", "linkedin", "drive"),
    ),
    "weather": (
        ("weather",),
        ("weather", "rain", "raining", "temperature", "hot", "cold", "forecast",
         "sunny", "snow", "wind", "umbrella", "outside"),
    ),
    "devices": (
        ("device_battery",),
        ("battery", "charge", "charging", "phone", "watch", "laptop", "mac",
         "device", "devices", "percent"),
    ),
    "messaging": (
        # find_contact travels with this group on purpose: resolving a name to
        # a number is a prerequisite for sending, so shipping send_message
        # without it guarantees a guessed number.
        ("send_message", "phone_open", "phone_notify", "find_contact"),
        ("text", "message", "imessage", "sms", "send", "tell", "notify",
         "notification", "call", "phone", "contact", "number", "mum", "mom",
         "dad", "reach"),
    ),
    "finance": (
        ("finances", "spending", "subscriptions", "savings_goal"),
        ("money", "spend", "spending", "spent", "budget", "finance",
         "finances", "financial", "subscription", "subscriptions", "savings",
         "save", "saving", "bank", "account", "transaction", "transactions",
         "afford", "cost", "bill", "bills", "rent", "expense", "expenses"),
    ),
    "jobs": (
        ("log_application", "list_applications", "stale_applications"),
        ("job", "jobs", "application", "applications", "applied", "apply",
         "tracker", "role", "position", "interview", "recruiter", "offer",
         "hiring", "posting", "follow up", "follow-ups", "followup",
         "heard back", "responded"),
    ),
    "email": (
        ("search_email", "job_email", "draft_email"),
        ("email", "emails", "inbox", "gmail", "mail", "draft", "reply",
         "unread", "message from", "wrote", "sent me"),
    ),
}



def _words(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9\s-]", " ", text.lower()) + " "


def select(question: str, all_names: list[str] | tuple[str, ...]) -> list[str]:
    """
    Return the tool names worth sending for this question.

    Never returns something not in `all_names`, so a tool being renamed or
    removed cannot produce a phantom entry.
    """
    padded = _words(question)

    matched: set[str] = set()
    hits: list[str] = []

    for domain, (tools, triggers) in GROUPS.items():
        for t in triggers:
            # Word-boundary match. Substring matching would fire "call" inside
            # "recall" and "open" inside "reopened".
            if re.search(rf"(?<![a-z]){re.escape(t)}(?![a-z])", padded):
                matched.update(tools)
                hits.append(domain)
                break

    # NOTHING matched. That means the question is about something the router
    # has no words for — which is exactly when guessing is most dangerous, and
    # exactly when the model most needs the full set to work out what to do.
    # An earlier version only failed open when the phrasing sounded like a
    # request, so "do the thing" and "what should I do next" got three tools
    # and Cass would have claimed he couldn't help.
    if not hits:
        return list(all_names)

    matched.update(CORE)
    out = [n for n in all_names if n in matched]
    return out or list(all_names)


def explain(question: str, all_names: list[str] | tuple[str, ...]) -> str:
    """Human-readable trace, for doctor.py and for debugging a bad routing."""
    chosen = select(question, all_names)
    saved = len(all_names) - len(chosen)
    return (f"{len(chosen)}/{len(all_names)} tools "
            f"({saved} withheld): {', '.join(chosen)}")
