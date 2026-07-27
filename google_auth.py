"""
google_auth.py — one login for Calendar, Sheets and Gmail.

Scopes are baked into token.json at consent time. Requesting them piecemeal
means a fresh browser consent every time you add an API, so everything Nova
will ever need is requested once, here.

If you change SCOPES later, delete token.json and re-run. The code detects a
scope mismatch and tells you rather than failing with something cryptic.

On the Gmail scopes specifically:

    gmail.readonly   Nova can read your mail. This is the biggest privacy
                     step in the project and also where most of the value is
                     (deadlines, recruiter replies, confirmations).

    gmail.compose    Writes drafts into your Drafts folder. Deliberately NOT
                     gmail.send — an assistant that can email a recruiter
                     unsupervised is a bad trade for saving one click.
"""

from __future__ import annotations

import os

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_FILE = os.path.join(BASE_DIR, "credentials.json")
TOKEN_FILE = os.path.join(BASE_DIR, "token.json")

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
]

_services: dict[str, object] = {}


def _valid_json(path: str) -> bool:
    import json

    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            json.load(f)
        return True
    except Exception:
        return False


def get_credentials() -> Credentials:
    creds = None

    if _valid_json(TOKEN_FILE):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        except Exception:
            creds = None

        # A token issued before a scope was added is silently useless — it
        # authenticates fine and then 403s on the new API. Catch it here.
        if creds and not set(SCOPES).issubset(set(creds.scopes or [])):
            missing = set(SCOPES) - set(creds.scopes or [])
            print("⚠️  token.json is missing scopes:")
            for m in missing:
                print(f"     {m}")
            print("   Deleting it and re-authorising.")
            try:
                os.remove(TOKEN_FILE)
            except OSError:
                pass
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not _valid_json(CREDENTIALS_FILE):
                raise FileNotFoundError(
                    "credentials.json missing or invalid.\n"
                    "  Google Cloud Console > APIs & Services > Credentials\n"
                    "  > OAuth client ID > Desktop app > download > rename to\n"
                    f"  {CREDENTIALS_FILE}"
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(creds.to_json())

    return creds


def service(name: str, version: str):
    """Cached API client. build() is slow, and Nova calls this constantly."""
    key = f"{name}:{version}"
    if key not in _services:
        _services[key] = build(name, version, credentials=get_credentials(),
                               cache_discovery=False)
    return _services[key]


def calendar():
    return service("calendar", "v3")


def sheets():
    return service("sheets", "v4")


def gmail():
    return service("gmail", "v1")


def status() -> dict:
    """Used by doctor.py — never raises."""
    out = {"credentials": _valid_json(CREDENTIALS_FILE),
           "token": _valid_json(TOKEN_FILE), "scopes": [], "ok": False}
    if out["token"]:
        try:
            c = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
            out["scopes"] = list(c.scopes or [])
            out["ok"] = set(SCOPES).issubset(set(out["scopes"]))
        except Exception:
            pass
    return out


if __name__ == "__main__":
    s = status()
    print(f"credentials.json : {'found' if s['credentials'] else 'MISSING'}")
    print(f"token.json       : {'found' if s['token'] else 'missing (will auth on first use)'}")
    if s["scopes"]:
        print("granted scopes:")
        for sc in s["scopes"]:
            print(f"   {sc.split('/')[-1]}")
    print(f"all scopes present: {s['ok']}")
    if not s["ok"]:
        print("\nRun any Nova command to trigger the consent flow.")
