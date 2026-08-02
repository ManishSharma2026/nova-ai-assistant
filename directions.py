"""
directions.py — "leave in twenty minutes."

The one feature that makes an assistant feel like it is paying attention:
it knows the interview is at two, knows it is in Bellevue, knows you are in
Bothell, knows the traffic, and tells you when to stand up.

    export GOOGLE_MAPS_API_KEY=...      # $200/month free credit

WITHOUT A KEY
Falls back to a straight-line distance estimate. Crude — it does not know
about bridges, motorways or traffic — but "roughly 25 minutes away" still
beats silence, and it means this is useful the moment you install it rather
than after you have been to the console again.

BUFFER
Departure time includes a buffer, default 10 minutes, because leaving at the
exact moment the maths says is how you arrive late. Parking, walking in,
finding the room — none of that is in the driving estimate.
"""

from __future__ import annotations

import math
import os
from datetime import datetime, timedelta

BUFFER_MIN = int(os.getenv("NOVA_LEAVE_BUFFER", "10"))
KEY = os.getenv("GOOGLE_MAPS_API_KEY", "")

# Rough city average including stops and turns. Deliberately pessimistic:
# a too-early estimate costs you a few idle minutes, a too-late one costs
# you the meeting.
CROW_FLY_MPH = 22.0


def _haversine_miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    R = 3958.8
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def travel_minutes(destination: str, arrive_by: datetime | None = None) -> tuple[int, str]:
    """
    (minutes, how_we_know). Never raises — a failed lookup returns an estimate
    and says so, because this sits in the path of a morning brief.
    """
    import location

    here = location.current()
    origin = f"{here['lat']},{here['lon']}"

    if KEY:
        try:
            import requests

            params = {
                "origins": origin,
                "destinations": destination,
                "key": KEY,
                "mode": "driving",
                "units": "imperial",
            }
            if arrive_by:
                params["arrival_time"] = int(arrive_by.timestamp())
            else:
                params["departure_time"] = "now"
                params["traffic_model"] = "best_guess"

            r = requests.get(
                "https://maps.googleapis.com/maps/api/distancematrix/json",
                params=params, timeout=10)
            r.raise_for_status()
            d = r.json()
            el = d["rows"][0]["elements"][0]
            if el.get("status") == "OK":
                secs = (el.get("duration_in_traffic") or el["duration"])["value"]
                how = "with current traffic" if "duration_in_traffic" in el else "driving"
                return max(1, round(secs / 60)), how
        except Exception:
            pass                       # fall through to the estimate

    # No key, or the lookup failed.
    try:
        import requests

        r = requests.get("https://nominatim.openstreetmap.org/search",
                         params={"q": destination, "format": "json", "limit": 1},
                         headers={"User-Agent": "Cass/1.0"}, timeout=8)
        hit = (r.json() or [None])[0]
        if hit:
            miles = _haversine_miles((here["lat"], here["lon"]),
                                     (float(hit["lat"]), float(hit["lon"])))
            return max(1, round(miles / CROW_FLY_MPH * 60)), "rough estimate, no traffic data"
    except Exception:
        pass

    return 0, "unknown"


def _next_event_with_location():
    """The next upcoming event that has somewhere to actually go."""
    try:
        from calendar_service import list_events_for_day
    except Exception:
        return None

    now = datetime.now().astimezone()
    for day in ("today", "tomorrow"):
        try:
            events = list_events_for_day(day) or []
        except Exception:
            return None
        for ev in events:
            loc = (ev.get("location") or "").strip()
            start = ev.get("start")
            if not loc or not start:
                continue
            if isinstance(start, str):
                continue
            if start > now:
                return {"title": ev.get("summary") or ev.get("title") or "your next event",
                        "start": start, "location": loc}
    return None


def leave_by(destination: str | None = None) -> str:
    if destination:
        mins, how = travel_minutes(destination)
        if not mins:
            return f"I couldn't work out how far {destination} is."
        return f"{destination} is about {mins} minutes away ({how})."

    ev = _next_event_with_location()
    if not ev:
        return ("Nothing upcoming has a location on it. Add an address to the "
                "event and I can tell you when to leave.")

    mins, how = travel_minutes(ev["location"], arrive_by=ev["start"])
    if not mins:
        return (f"{ev['title']} is at {ev['start'].strftime('%-I:%M')} "
                f"at {ev['location']}, but I couldn't work out the drive.")

    depart = ev["start"] - timedelta(minutes=mins + BUFFER_MIN)
    now = datetime.now().astimezone()
    delta = round((depart - now).total_seconds() / 60)

    when = ev["start"].strftime("%-I:%M")
    if delta <= 0:
        return (f"{ev['title']} is at {when} and it's {mins} minutes away — "
                f"you should already be moving.")
    if delta < 60:
        return (f"Leave in {delta} minutes for {ev['title']} at {when}. "
                f"{mins} minutes away {how}.")
    return (f"{ev['title']} at {when}, {mins} minutes away. "
            f"Leave by {depart.strftime('%-I:%M')}.")


if __name__ == "__main__":
    import sys

    print(f"Maps key: {'set' if KEY else 'not set — using rough estimates'}")
    print(leave_by(" ".join(sys.argv[1:]) or None))
