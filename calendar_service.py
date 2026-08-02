import os
import re
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CREDENTIALS_FILE = os.path.join(BASE_DIR, "credentials.json")
TOKEN_FILE = os.path.join(BASE_DIR, "token.json")

LOCAL_TZ_NAME = os.getenv("NOVA_TIMEZONE", "America/Los_Angeles")
LOCAL_TZ = ZoneInfo(LOCAL_TZ_NAME)

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]


def _is_valid_json_file(path):
    if not os.path.exists(path):
        return False

    try:
        if os.path.getsize(path) == 0:
            return False

        with open(path, "r", encoding="utf-8") as file:
            json.load(file)

        return True
    except Exception:
        return False


def get_calendar_service():
    """
    Delegates to google_auth so Calendar, Sheets and Gmail share one token.
    Requesting scopes separately would mean a fresh browser consent every
    time another API is added.
    """
    try:
        import google_auth

        return google_auth.calendar()
    except ImportError:
        pass
    return _legacy_calendar_service()


def _legacy_calendar_service():
    creds = None

    if os.path.exists(TOKEN_FILE):
        if _is_valid_json_file(TOKEN_FILE):
            try:
                creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
            except Exception:
                try:
                    os.remove(TOKEN_FILE)
                except OSError:
                    pass
                creds = None
        else:
            try:
                os.remove(TOKEN_FILE)
            except OSError:
                pass

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not _is_valid_json_file(CREDENTIALS_FILE):
                raise FileNotFoundError(
                    "credentials.json is missing, empty, or invalid. "
                    "Download OAuth Desktop credentials from Google Cloud and put it in ~/nova-assistant/credentials.json"
                )

            flow = InstalledAppFlow.from_client_secrets_file(
                CREDENTIALS_FILE,
                SCOPES,
            )

            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "w", encoding="utf-8") as token:
            token.write(creds.to_json())

    return build("calendar", "v3", credentials=creds)


WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}


def get_day_date(day_text=None):
    """
    Resolve a spoken day to a real date.

    This used to understand exactly two words — "tomorrow", and everything
    else meaning today. So "gym on Monday at six" silently booked itself for
    today at six. A calendar that quietly picks the wrong day is worse than
    one that refuses, because you only find out by missing the thing.
    """
    now = datetime.now(LOCAL_TZ)
    today = now.date()
    text = (day_text or "today").lower().strip()

    if "day after tomorrow" in text:
        return today + timedelta(days=2)
    if "tomorrow" in text:
        return today + timedelta(days=1)
    if "yesterday" in text:
        return today - timedelta(days=1)
    if "today" in text or "tonight" in text or "this afternoon" in text \
            or "this morning" in text or "this evening" in text:
        return today

    # "in 3 days"
    m = re.search(r"\bin\s+(\d{1,2})\s+days?\b", text)
    if m:
        return today + timedelta(days=int(m.group(1)))

    # "july 5", "5 july", "jul 5th"
    for name, num in MONTHS.items():
        if re.search(rf"\b{name}\b", text):
            d = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", text)
            if d:
                day = int(d.group(1))
                year = now.year
                try:
                    cand = datetime(year, num, day).date()
                except ValueError:
                    break
                # A month already past means they mean next year.
                if cand < today:
                    try:
                        cand = datetime(year + 1, num, day).date()
                    except ValueError:
                        pass
                return cand
            break

    # "7/5" or "7-5"
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})\b", text)
    if m:
        try:
            cand = datetime(now.year, int(m.group(1)), int(m.group(2))).date()
            if cand < today:
                cand = datetime(now.year + 1, int(m.group(1)), int(m.group(2))).date()
            return cand
        except ValueError:
            pass

    # Weekday names. Bare "monday" means the NEXT monday — saying it on a
    # Monday almost always means the coming one, not five minutes ago.
    for name, idx in WEEKDAYS.items():
        if re.search(rf"\b{name}\b", text):
            ahead = (idx - today.weekday()) % 7
            if ahead == 0:
                ahead = 7
            if re.search(rf"\bnext\s+{name}\b", text):
                ahead += 7 if ahead <= 7 else 0
            return today + timedelta(days=ahead)

    return today


def get_day_window(day_text=None):
    date_value = get_day_date(day_text)

    start = datetime(
        date_value.year,
        date_value.month,
        date_value.day,
        0,
        0,
        tzinfo=LOCAL_TZ,
    )

    end = start + timedelta(days=1)
    return start, end


def list_events_for_day(day_text=None):
    service = get_calendar_service()
    start, end = get_day_window(day_text)

    result = (
        service.events()
        .list(
            calendarId="primary",
            timeMin=start.isoformat(),
            timeMax=end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )

    raw_events = result.get("items", [])
    events = []

    for item in raw_events:
        start_data = item.get("start", {})
        end_data = item.get("end", {})

        start_raw = start_data.get("dateTime") or start_data.get("date")
        end_raw = end_data.get("dateTime") or end_data.get("date")

        is_all_day = "date" in start_data and "dateTime" not in start_data

        if is_all_day:
            start_dt = datetime.fromisoformat(start_raw).replace(tzinfo=LOCAL_TZ)
            end_dt = start_dt + timedelta(days=1)
        else:
            start_dt = datetime.fromisoformat(start_raw).astimezone(LOCAL_TZ)
            end_dt = datetime.fromisoformat(end_raw).astimezone(LOCAL_TZ)

        events.append(
            {
                "id": item.get("id"),
                "title": item.get("summary", "Untitled event"),
                "start": start_dt,
                "end": end_dt,
                "location": item.get("location", ""),
                "description": item.get("description", ""),
                "all_day": is_all_day,
            }
        )

    return events


def format_event_time(event):
    if event.get("all_day"):
        return "All day"

    return event["start"].strftime("%I:%M %p").lstrip("0")


def format_events_for_speech(events, day_text="today"):
    label = "tomorrow" if "tomorrow" in day_text.lower() else "today"

    if not events:
        return f"No calendar events {label}."

    parts = []

    for event in events[:5]:
        title = event["title"]
        time_text = format_event_time(event)
        parts.append(f"{title} at {time_text}")

    if len(events) == 1:
        return f"One event {label}: {parts[0]}."

    joined = "; ".join(parts)

    if len(events) > 5:
        return f"{len(events)} events {label}. First: {joined}."

    return f"{len(events)} events {label}: {joined}."


def write_agenda_file(events, agenda_file_path):
    agenda = []

    for index, event in enumerate(events):
        agenda.append(
            {
                "time": format_event_time(event),
                "title": event["title"],
                "badge": "Next" if index == 0 else "",
                "active": index == 0,
            }
        )

    if not agenda:
        agenda = [
            {
                "time": "--",
                "title": "No calendar events",
                "badge": "",
                "active": True,
            }
        ]

    os.makedirs(os.path.dirname(agenda_file_path), exist_ok=True)

    temp_file = agenda_file_path + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump({"agenda": agenda}, file, indent=2)

    os.replace(temp_file, agenda_file_path)


def parse_time(hour_text, minute_text=None, ampm=None):
    hour = int(hour_text)
    minute = int(minute_text or 0)

    if ampm:
        ampm = ampm.lower()

        if ampm == "pm" and hour != 12:
            hour += 12

        if ampm == "am" and hour == 12:
            hour = 0
    else:
        if 1 <= hour <= 7:
            hour += 12

    return hour, minute


def parse_event_request(text):
    original = text.strip()
    lowered = original.lower()

    # Hand the WHOLE phrase to the resolver rather than pre-deciding between
    # today and tomorrow here. The old two-way check is what made "Monday"
    # fall through to today.
    event_date = get_day_date(lowered)

    time_match = re.search(
        r"\b(?:at|from)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
        lowered,
    )

    if not time_match:
        return None

    start_hour, start_minute = parse_time(
        time_match.group(1),
        time_match.group(2),
        time_match.group(3),
    )

    start_dt = datetime(
        event_date.year,
        event_date.month,
        event_date.day,
        start_hour,
        start_minute,
        tzinfo=LOCAL_TZ,
    )

    end_dt = start_dt + timedelta(hours=1)

    to_match = re.search(
        r"\bto\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
        lowered,
    )

    if to_match:
        end_hour, end_minute = parse_time(
            to_match.group(1),
            to_match.group(2),
            to_match.group(3) or time_match.group(3),
        )

        end_dt = datetime(
            event_date.year,
            event_date.month,
            event_date.day,
            end_hour,
            end_minute,
            tzinfo=LOCAL_TZ,
        )

        if end_dt <= start_dt:
            end_dt += timedelta(hours=12)

    title = original

    title = re.sub(
        r"^(nova\s+)?(add|create|schedule|put)\s+",
        "",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\b(to|on)\s+my\s+calendar\b",
        "",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\b(calendar event|event|meeting)\b",
        "",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\b(today|tomorrow)\b",
        "",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\b(at|from)\s+\d{1,2}(?::\d{2})?\s*(am|pm)?\b.*",
        "",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(r"\s+", " ", title).strip(" ,.-")

    if not title:
        title = "New event"

    return {
        "title": title,
        "start": start_dt,
        "end": end_dt,
    }


def create_calendar_event(title, start_dt, end_dt):
    service = get_calendar_service()

    event_body = {
        "summary": title,
        "start": {
            "dateTime": start_dt.isoformat(),
            "timeZone": LOCAL_TZ_NAME,
        },
        "end": {
            "dateTime": end_dt.isoformat(),
            "timeZone": LOCAL_TZ_NAME,
        },
    }

    return (
        service.events()
        .insert(calendarId="primary", body=event_body)
        .execute()
    )