"""
gmail_service.py — read the inbox, draft replies, never send.

Nova can read your mail and write drafts. She cannot send. That is a design
decision, not a missing feature: during a job search, an assistant that can
email a recruiter without you seeing it first is a bad trade for saving one
click. Drafts land in your Drafts folder and you press send.

What this is actually for:
  · deadlines and interview times buried in email you never calendared
  · which applications got replies, so the tracker reflects reality
  · follow-up drafts written with the original thread in context
"""

from __future__ import annotations

import base64
import re
from email.message import EmailMessage

import google_auth

# Keep bodies small. Full emails are mostly quoted history and signatures,
# and every character costs tokens and latency.
MAX_BODY_CHARS = 1500


def _header(msg: dict, name: str) -> str:
    for h in msg.get("payload", {}).get("headers", []):
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def _body(payload: dict) -> str:
    """Prefer text/plain; fall back to stripping tags off text/html."""
    if payload.get("body", {}).get("data"):
        raw = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "ignore")
        if payload.get("mimeType") == "text/html":
            raw = re.sub(r"<[^>]+>", " ", raw)
        return raw

    for part in payload.get("parts", []) or []:
        if part.get("mimeType") == "text/plain":
            got = _body(part)
            if got:
                return got
    for part in payload.get("parts", []) or []:
        got = _body(part)
        if got:
            return got
    return ""


def _clean(text: str) -> str:
    text = re.sub(r"^\s*>.*$", "", text, flags=re.M)      # quoted replies
    text = re.sub(r"https?://\S{60,}", "[link]", text)     # tracking URLs
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_BODY_CHARS]


def search(query: str, limit: int = 10) -> list[dict]:
    """
    `query` is Gmail search syntax — the same thing you type in the box:
        is:unread
        newer_than:3d
        from:recruiter@company.com
        subject:interview
    """
    svc = google_auth.gmail()
    res = svc.users().messages().list(
        userId="me", q=query, maxResults=limit).execute()

    out = []
    for ref in res.get("messages", []) or []:
        msg = svc.users().messages().get(
            userId="me", id=ref["id"], format="full").execute()
        out.append({
            "id": msg["id"],
            "thread_id": msg["threadId"],
            "from": _header(msg, "From"),
            "to": _header(msg, "To"),
            "subject": _header(msg, "Subject"),
            "date": _header(msg, "Date"),
            "snippet": msg.get("snippet", ""),
            "body": _clean(_body(msg.get("payload", {}))),
        })
    return out


def recent(days: int = 2, limit: int = 15) -> list[dict]:
    return search(f"newer_than:{days}d -category:promotions -category:social", limit)


def job_replies(days: int = 14, limit: int = 20) -> list[dict]:
    """Mail that looks like it is about an application."""
    terms = ("application OR interview OR recruiter OR position OR "
             "candidate OR \"thank you for applying\" OR offer")
    return search(f"newer_than:{days}d ({terms})", limit)


def create_draft(to: str, subject: str, body: str,
                 thread_id: str = "", reply_to_id: str = "") -> str:
    """Write a draft. Nothing is sent."""
    svc = google_auth.gmail()

    m = EmailMessage()
    m["To"] = to
    m["Subject"] = subject
    m.set_content(body)

    if reply_to_id:
        try:
            orig = svc.users().messages().get(
                userId="me", id=reply_to_id, format="metadata",
                metadataHeaders=["Message-ID"]).execute()
            mid = _header(orig, "Message-ID")
            if mid:
                m["In-Reply-To"] = mid
                m["References"] = mid
        except Exception:
            pass

    payload = {"message": {"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()}}
    if thread_id:
        payload["message"]["threadId"] = thread_id

    draft = svc.users().drafts().create(userId="me", body=payload).execute()
    return (f"Draft saved to '{subject}' for {to}. "
            f"Review it in Gmail before sending. (id {draft['id']})")


def summarise(messages: list[dict]) -> str:
    """Compact digest for the model — subjects and senders, not full bodies."""
    if not messages:
        return "No matching email."
    lines = []
    for m in messages:
        sender = re.sub(r"<.*?>", "", m["from"]).strip().strip('"')
        lines.append(f"- {sender} | {m['subject']} | {m['snippet'][:110]}")
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        msgs = recent(2, 5)
        print(f"{len(msgs)} recent message(s):\n")
        print(summarise(msgs))
        print("\nJob-related in the last 14 days:")
        print(summarise(job_replies(14, 5)))
    except Exception as e:
        print("error:", e)
