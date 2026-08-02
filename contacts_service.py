"""
contacts_service.py — turn "mum" into a phone number.

Without this, send_message is guessing. With it, "text mum I'll be late"
resolves to a real number before anything is sent.

The whole contact list is fetched once and cached in memory. A few hundred
contacts is a trivial amount of data, and it means name matching is instant
and works with no network — which matters because this sits in the path of
every message you send.

Matching is deliberately strict about WHICH match it will act on. Fuzzy
matching a name and then texting the wrong person is a mistake you cannot
take back, so an ambiguous name returns every candidate and lets the caller
ask rather than picking the most likely one.
"""

from __future__ import annotations

import re
import time

_cache: list[dict] | None = None
_cached_at = 0.0
CACHE_SECONDS = 1800


def _load(force: bool = False) -> list[dict]:
    global _cache, _cached_at
    if _cache is not None and not force and time.time() - _cached_at < CACHE_SECONDS:
        return _cache

    import google_auth

    people = google_auth.people()
    out: list[dict] = []
    token = None
    while True:
        resp = people.people().connections().list(
            resourceName="people/me",
            pageSize=1000,
            personFields="names,phoneNumbers,emailAddresses,nicknames",
            pageToken=token,
        ).execute()

        for p in resp.get("connections", []):
            names = p.get("names") or []
            name = names[0].get("displayName", "") if names else ""
            nicks = [n.get("value", "") for n in (p.get("nicknames") or [])]
            phones = [x.get("value", "") for x in (p.get("phoneNumbers") or [])]
            emails = [x.get("value", "") for x in (p.get("emailAddresses") or [])]
            if name and (phones or emails):
                out.append({"name": name, "nicknames": nicks,
                            "phones": phones, "emails": emails})

        token = resp.get("nextPageToken")
        if not token:
            break

    _cache, _cached_at = out, time.time()
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z\s]", "", (s or "").lower()).strip()


def find(query: str) -> list[dict]:
    """
    Contacts matching `query`, best first.

    Exact and first-name matches rank above substring matches, so "Sam"
    finds Sam before it finds Samantha.
    """
    q = _norm(query)
    if not q:
        return []

    try:
        contacts = _load()
    except Exception:
        return []

    exact, first, partial = [], [], []
    for c in contacts:
        name = _norm(c["name"])
        nicks = [_norm(n) for n in c["nicknames"]]

        if q == name or q in nicks:
            exact.append(c)
        elif name.split() and name.split()[0] == q:
            first.append(c)
        elif q in name:
            partial.append(c)

    return exact + first + partial


def phone_for(query: str) -> tuple[str | None, str]:
    """
    (number, note). Never guesses between people — an ambiguous name comes
    back as None with the candidates listed, because sending a message to
    the wrong person cannot be undone.
    """
    hits = find(query)
    if not hits:
        return None, f"No contact matching '{query}'."

    named = {h["name"] for h in hits}
    if len(named) > 1:
        return None, (f"Several contacts match '{query}': "
                      f"{', '.join(sorted(named)[:5])}. Which one?")

    c = hits[0]
    if not c["phones"]:
        return None, f"{c['name']} has no phone number saved."
    return c["phones"][0], c["name"]


def email_for(query: str) -> tuple[str | None, str]:
    hits = find(query)
    if not hits:
        return None, f"No contact matching '{query}'."
    named = {h["name"] for h in hits}
    if len(named) > 1:
        return None, (f"Several contacts match '{query}': "
                      f"{', '.join(sorted(named)[:5])}. Which one?")
    c = hits[0]
    if not c["emails"]:
        return None, f"{c['name']} has no email saved."
    return c["emails"][0], c["name"]


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        for c in find(" ".join(sys.argv[1:]))[:5]:
            print(f"  {c['name']:28} {', '.join(c['phones'][:2]) or '(no phone)'}")
    else:
        try:
            print(f"{len(_load())} contacts available")
        except Exception as e:
            print(f"Could not read contacts: {e}")
