"""
sheets_service.py — your job tracker, reachable from anywhere.

A local .xlsx only works at your desk. A Google Sheet works from the Dell,
from Cloud Run, and from your phone on the bus — which is the whole point of
"log this job" being useful at the moment you apply rather than that evening.

Column mapping is read from row 1 at runtime rather than hard-coded. Your
sheet already has whatever headers it has, and this adapts to them instead of
making you restructure. Fuzzy matching means "Company", "company name" and
"Employer" all resolve to the same field.

    export NOVA_SHEET_ID=<the long id in the sheet URL>
    export NOVA_SHEET_TAB=Applications        # optional, defaults to first tab
"""

from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

import google_auth

LOCAL_TZ = ZoneInfo(os.getenv("NOVA_TIMEZONE", "America/Los_Angeles"))
SHEET_ID = os.getenv("NOVA_SHEET_ID", "")
SHEET_TAB = os.getenv("NOVA_SHEET_TAB", "")

# canonical field -> things it might be called in your sheet
ALIASES = {
    "company":  ["company", "company name", "employer", "organisation", "organization"],
    "role":     ["role", "position", "title", "job title", "job"],
    "location": ["location", "city", "where", "place"],
    "date":     ["date", "date applied", "applied", "applied on", "application date"],
    "status":   ["status", "stage", "state", "result", "outcome"],
    "link":     ["link", "url", "job link", "posting", "job url", "source"],
    "notes":    ["notes", "note", "comments", "comment"],
    # "comp" deliberately omitted — it is a substring of "company" and was
    # mapping salary onto the company column.
    "salary":   ["salary", "pay", "compensation", "rate"],
}


def _sheet_id() -> str:
    if not SHEET_ID:
        raise RuntimeError(
            "NOVA_SHEET_ID is not set. Open your tracker in Google Sheets and "
            "copy the id from the URL:\n"
            "  docs.google.com/spreadsheets/d/<THIS_PART>/edit"
        )
    return SHEET_ID


def _tab() -> str:
    if SHEET_TAB:
        return SHEET_TAB
    meta = google_auth.sheets().spreadsheets().get(
        spreadsheetId=_sheet_id()).execute()
    return meta["sheets"][0]["properties"]["title"]


def headers() -> list[str]:
    r = google_auth.sheets().spreadsheets().values().get(
        spreadsheetId=_sheet_id(), range=f"{_tab()}!1:1").execute()
    return [h.strip() for h in (r.get("values") or [[]])[0]]


def _map_columns(hdrs: list[str]) -> dict[str, int]:
    """
    canonical field -> column index.

    Two rules learned the hard way:
      · match on whole words, not substrings. "comp" inside "company" once
        mapped salary onto the company column, which would overwrite company
        names with pay figures.
      · never claim a column another field already took. A wrong mapping
        silently corrupts your tracker, so leaving a field unmapped is
        strictly better than guessing.
    """
    import re

    out: dict[str, int] = {}
    taken: set[int] = set()
    lowered = [h.lower().strip() for h in hdrs]

    # pass 1: exact header match
    for field, names in ALIASES.items():
        for i, h in enumerate(lowered):
            if i not in taken and h in names:
                out[field] = i
                taken.add(i)
                break

    # pass 2: whole-word match, so "Date Applied (PST)" still finds "date applied"
    for field, names in ALIASES.items():
        if field in out:
            continue
        for i, h in enumerate(lowered):
            if i in taken:
                continue
            if any(re.search(rf"\b{re.escape(n)}\b", h) for n in names):
                out[field] = i
                taken.add(i)
                break

    return out


def add_application(company: str, role: str = "", location: str = "",
                    link: str = "", status: str = "Applied",
                    notes: str = "", date: str = "") -> str:
    hdrs = headers()
    if not hdrs:
        return "That sheet has no header row, so I cannot tell which column is which."

    cols = _map_columns(hdrs)
    if "company" not in cols:
        return (f"I could not find a company column. Headers I see: "
                f"{', '.join(hdrs)}")

    values = {
        "company": company,
        "role": role,
        "location": location,
        "link": link,
        "status": status,
        "notes": notes,
        "date": date or datetime.now(LOCAL_TZ).strftime("%Y-%m-%d"),
    }

    row = [""] * len(hdrs)
    for field, idx in cols.items():
        if values.get(field):
            row[idx] = values[field]

    google_auth.sheets().spreadsheets().values().append(
        spreadsheetId=_sheet_id(),
        range=f"{_tab()}!A:A",
        valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS",
        body={"values": [row]},
    ).execute()

    return f"Added {company}" + (f" — {role}" if role else "") + " to your tracker."


def list_applications(limit: int = 20) -> list[dict]:
    r = google_auth.sheets().spreadsheets().values().get(
        spreadsheetId=_sheet_id(), range=_tab()).execute()
    rows = r.get("values") or []
    if len(rows) < 2:
        return []

    hdrs = [h.strip() for h in rows[0]]
    cols = _map_columns(hdrs)

    out = []
    for raw in rows[1:]:
        item = {}
        for field, idx in cols.items():
            item[field] = raw[idx] if idx < len(raw) else ""
        if any(item.values()):
            out.append(item)
    return out[-limit:]


def stale_applications(days: int = 7) -> list[dict]:
    """Applied at least `days` ago and still sitting at the default status."""
    from datetime import date

    out = []
    today = date.today()
    for a in list_applications(limit=500):
        d = (a.get("date") or "").strip()
        st = (a.get("status") or "").lower()
        if not d or st not in ("", "applied", "submitted", "pending"):
            continue
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%m/%d/%y"):
            try:
                applied = datetime.strptime(d, fmt).date()
                age = (today - applied).days
                if age >= days:
                    out.append({**a, "days_ago": age})
                break
            except ValueError:
                continue
    return sorted(out, key=lambda x: -x["days_ago"])


if __name__ == "__main__":
    try:
        print("sheet:", _sheet_id())
        print("tab  :", _tab())
        h = headers()
        print("headers:", h)
        print("mapped :", _map_columns(h))
        apps = list_applications(5)
        print(f"\nlast {len(apps)} application(s):")
        for a in apps:
            print("  ", a)
        stale = stale_applications(7)
        print(f"\n{len(stale)} waiting 7+ days")
    except Exception as e:
        print("error:", e)
