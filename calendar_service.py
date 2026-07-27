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


def get_day_date(day_text=None):
    now = datetime.now(LOCAL_TZ)
    text = (day_text or "today").lower()

    if "tomorrow" in text:
        return now.date() + timedelta(days=1)

    return now.date()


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

    day_text = "tomorrow" if "tomorrow" in lowered else "today"
    event_date = get_day_date(day_text)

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