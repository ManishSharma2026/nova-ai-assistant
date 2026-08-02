"""
tasks_service.py — Google Tasks, so a task added here shows up on your phone.

Cass already has local tasks in store.py. This is different in one way that
matters: Google Tasks syncs with Reminders on iOS and the Tasks panel in
Gmail, so something added by voice at the desk is on your phone before you
have stood up. Local tasks never leave the Mac.

Both exist on purpose. Local is instant and works offline; Google is shared.
add() writes to Google and lets store.py keep its own copy, so nothing is
lost if you are offline when you think of something.
"""

from __future__ import annotations

from datetime import datetime, timezone

LIST_CACHE: str | None = None


def _svc():
    import google_auth

    return google_auth.tasks()


def _default_list() -> str:
    """The primary task list id, cached — it never changes."""
    global LIST_CACHE
    if LIST_CACHE:
        return LIST_CACHE
    lists = _svc().tasklists().list(maxResults=10).execute()
    items = lists.get("items", [])
    if not items:
        raise RuntimeError("no Google task lists found")
    LIST_CACHE = items[0]["id"]
    return LIST_CACHE


def add(title: str, due: datetime | None = None, notes: str = "") -> str:
    body: dict = {"title": title}
    if notes:
        body["notes"] = notes
    if due:
        # Google Tasks stores due dates as RFC3339 but ignores the time part,
        # so there is no point pretending "3pm" will survive the round trip.
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        body["due"] = due.astimezone(timezone.utc).strftime("%Y-%m-%dT00:00:00.000Z")

    _svc().tasks().insert(tasklist=_default_list(), body=body).execute()
    when = f" for {due.strftime('%A')}" if due else ""
    return f"Added '{title}'{when} — it will show up on your phone."


def open_tasks(limit: int = 20) -> list[dict]:
    resp = _svc().tasks().list(
        tasklist=_default_list(),
        showCompleted=False,
        maxResults=limit,
    ).execute()
    out = []
    for t in resp.get("items", []):
        out.append({"id": t["id"], "title": t.get("title", ""),
                    "due": t.get("due", "")})
    return out


def complete(title: str) -> str:
    """
    Mark the first open task whose title contains `title`.

    Substring matching is right here and wrong for contacts: completing the
    wrong task is trivially undoable, texting the wrong person is not.
    """
    lst = _default_list()
    want = title.lower().strip()
    for t in open_tasks(100):
        if want in t["title"].lower():
            _svc().tasks().patch(
                tasklist=lst, task=t["id"], body={"status": "completed"}
            ).execute()
            return f"Marked '{t['title']}' done."
    return f"No open task matching '{title}'."


if __name__ == "__main__":
    try:
        for t in open_tasks():
            due = f"  (due {t['due'][:10]})" if t["due"] else ""
            print(f"  · {t['title']}{due}")
    except Exception as e:
        print(f"Could not read Google Tasks: {e}")
