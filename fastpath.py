"""
fastpath.py — answer without waking the model.

Most of what you say to an assistant is not ambiguous. "Open Chrome" has
exactly one meaning. Sending it to an LLM costs 1-3 seconds, one request
against a metered free tier, and introduces a chance of the model choosing
wrong — to do something a regex does perfectly in under a millisecond.

So: try here first, fall through to the brain when it is genuinely unclear.

    "open chrome"            -> fast path   (~0ms, free)
    "am I free Thursday?"    -> brain       (needs interpretation)

This is not a shortcut hack; it is the correct split. Use AI for ambiguity,
code for execution. The measurable wins are latency on the commands you say
most often, and not spending scarce free-tier requests on the clock.
"""

from __future__ import annotations

import re

import nova_tools

# (pattern, tool, static args, group->arg mapping)
RULES: list[tuple[str, str, dict, dict]] = [
    # time / date
    (r"^(what'?s? (the )?)?(time|date)( is it)?\s*\??$", "get_datetime", {}, {}),
    (r"^what day is it\s*\??$", "get_datetime", {}, {}),

    # calendar — only the unambiguous phrasings
    (r"^(what'?s? on (my )?)?(calendar|schedule|agenda)( today)?\s*\??$",
     "read_calendar", {"day": "today"}, {}),
    (r"^(what'?s? on (my )?)?(calendar|schedule|agenda) tomorrow\s*\??$",
     "read_calendar", {"day": "tomorrow"}, {}),
    (r"^what('?s| is) (on )?today\s*\??$", "read_calendar", {"day": "today"}, {}),

    # apps
    (r"^(open|launch|start) (?P<name>[\w\s]+?)( app)?\s*$", "open_app", {}, {"name": "name"}),

    # websites
    (r"^(open|go to|pull up) (?P<site>github|youtube|gmail|linkedin|drive|google)\s*$",
     "open_website", {}, {"site": "site"}),

    # tasks
    (r"^(what are my |list (my )?|show (my )?)?(tasks|todos|to dos)\s*\??$",
     "list_tasks", {}, {}),
    (r"^(add|new) task (?P<title>.+)$", "add_task", {}, {"title": "title"}),

    # memory
    (r"^what do you know about (me|my) (?P<key>[\w\s]+)\s*\??$",
     "recall", {}, {"key": "key"}),
]

_COMPILED = [(re.compile(p, re.I), tool, static, groups)
             for p, tool, static, groups in RULES]

# "open chrome" must hit the app path, but "open the pod bay doors" must not.
_KNOWN_APPS = set(nova_tools.APPS.keys())
_KNOWN_SITES = set(nova_tools.SITES.keys())


def _clean(text: str) -> str:
    t = text.strip().lower()
    t = re.sub(r"^(nova|hey nova|ok nova)[,\s]+", "", t)
    t = re.sub(r"^(please|can you|could you|would you)\s+", "", t)
    t = re.sub(r"\s+", " ", t).strip(" .!,")
    return t


def match(text: str) -> tuple[str, dict] | None:
    """Return (tool_name, args) if this is unambiguous, else None."""
    t = _clean(text)
    if not t:
        return None

    for rx, tool, static, groups in _COMPILED:
        m = rx.match(t)
        if not m:
            continue

        args = dict(static)
        for arg_name, group_name in groups.items():
            val = (m.groupdict().get(group_name) or "").strip()
            if not val:
                return None
            args[arg_name] = val

        # Guard the greedy patterns: only claim it if we actually know the
        # target. Otherwise let the brain interpret it.
        if tool == "open_app" and args.get("name", "").lower() not in _KNOWN_APPS:
            if args.get("name", "").lower() in _KNOWN_SITES:
                return ("open_website", {"site": args["name"].lower()})
            return None
        if tool == "open_website" and args.get("site", "").lower() not in _KNOWN_SITES:
            return None

        return (tool, args)

    return None


def try_run(text: str) -> str | None:
    """Run the fast path if it applies. Returns the spoken result, or None."""
    hit = match(text)
    if not hit:
        return None
    tool, args = hit
    return nova_tools.dispatch(tool, args)


if __name__ == "__main__":
    samples = [
        "what time is it", "Nova, open chrome", "open spotify",
        "what's on my calendar", "what's on my calendar tomorrow",
        "list my tasks", "add task renew insurance", "open github",
        # these must fall through to the brain:
        "am I free thursday afternoon", "open the pod bay doors",
        "move my gym session to seven", "how was my week",
    ]
    for s in samples:
        hit = match(s)
        print(f"{'FAST ' if hit else 'brain'}  {s:<34} {hit or ''}")
