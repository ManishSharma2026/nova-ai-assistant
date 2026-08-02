"""
location.py — where you are, without asking anyone.

Three sources, best first:

  1. NOVA_LAT / NOVA_LON     you set it, nothing can be wrong
  2. CoreLocation            macOS, precise, free, no account, works offline
  3. IP geolocation          city-level, no permission prompt, needs network

Cached for an hour. You do not move fast enough to justify asking more often,
and CoreLocation costs a process spawn.

WHY THIS MATTERS MORE THAN IT SOUNDS
weather.py had Seattle's coordinates hardcoded as the default, so unless you
happened to be in downtown Seattle every forecast was quietly for somewhere
else. Location is also the thing that makes travel time possible: "leave in
twenty minutes" needs to know where you are leaving from.

PRIVACY
CoreLocation resolves on-device — nothing is transmitted. The IP fallback
does contact a third party, so it is last and can be turned off entirely with
NOVA_LOCATION_IP=0 if you would rather be wrong than be looked up.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

_warned_why = False
_cache: dict | None = None
_cached_at = 0.0
# An hour was fine when this only answered "which city". Now that it can say
# which building, an hour is too stale — you can be at a hotel, then a café,
# then home inside one cache window. Five minutes: fresh enough to follow you,
# infrequent enough that the GPS cost is irrelevant.
CACHE_SECONDS = int(os.getenv("NOVA_LOCATION_CACHE", "300"))

# Only used if every other source fails AND nothing is configured.
FALLBACK = (47.6062, -122.3321, "Seattle")


def _from_env() -> dict | None:
    lat, lon = os.getenv("NOVA_LAT"), os.getenv("NOVA_LON")
    if lat and lon:
        try:
            return {"lat": float(lat), "lon": float(lon),
                    "place": os.getenv("NOVA_PLACE", ""), "source": "configured"}
        except ValueError:
            return None
    return None


def _from_corelocation() -> dict | None:
    """
    Ask macOS. Requires the user to allow location for whatever runs this —
    Terminal, or the built binary. Returns None rather than raising if the
    permission was refused, because a refused permission is a normal answer.
    """
    if sys.platform != "darwin":
        return None

    base = os.path.dirname(os.path.abspath(__file__))
    # Bundled version first — a loose binary cannot get location permission on
    # modern macOS, so if both exist the .app is the one that will work.
    for helper in (os.path.join(base, "whereami.app/Contents/MacOS/whereami"),
                   os.path.join(base, "whereami")):
        if not (os.path.exists(helper) and os.access(helper, os.X_OK)):
            continue
        try:
            out = subprocess.run([helper], capture_output=True, text=True, timeout=15)
            if out.returncode == 0 and out.stdout.strip():
                d = json.loads(out.stdout)
                if "lat" in d and "lon" in d:
                    d["source"] = "corelocation"
                    return d
            # Surface the reason once rather than failing silently — a
            # permissions problem that looks like "no location" is the kind of
            # thing you spend an evening on.
            if out.stderr.strip():
                global _warned_why
                if not _warned_why:
                    _warned_why = True
                    print(f"📍 {out.stderr.strip().splitlines()[0]}")
        except Exception:
            pass

    # CoreLocationCLI, if it happens to be installed via brew.
    cli = shutil.which("CoreLocationCLI")
    if cli:
        try:
            out = subprocess.run([cli, "-once", "-format", "%latitude %longitude"],
                                 capture_output=True, text=True, timeout=10)
            parts = out.stdout.split()
            if len(parts) >= 2:
                return {"lat": float(parts[0]), "lon": float(parts[1]),
                        "place": "", "source": "corelocation"}
        except Exception:
            pass
    return None


def _from_ip() -> dict | None:
    if os.getenv("NOVA_LOCATION_IP", "1") == "0":
        return None
    try:
        import requests

        r = requests.get("https://ipapi.co/json/", timeout=6)
        r.raise_for_status()
        d = r.json()
        if d.get("latitude") is not None:
            place = ", ".join(x for x in (d.get("city"), d.get("region")) if x)
            return {"lat": float(d["latitude"]), "lon": float(d["longitude"]),
                    "place": place, "source": "ip"}
    except Exception:
        pass
    return None


def current(force: bool = False) -> dict:
    """
    Best available location: {lat, lon, place, source}.

    Always returns something. An assistant that cannot answer "what's the
    weather" because it does not know where you are is worse than one that
    assumes your usual city and says so.
    """
    global _cache, _cached_at

    if not force and _cache and time.time() - _cached_at < CACHE_SECONDS:
        return _cache

    for fn in (_from_env, _from_corelocation, _from_ip):
        got = fn()
        if got:
            _cache, _cached_at = got, time.time()
            return got

    _cache = {"lat": FALLBACK[0], "lon": FALLBACK[1],
              "place": FALLBACK[2], "source": "fallback"}
    _cached_at = time.time()
    return _cache


def known() -> bool:
    """False when we are guessing. Callers should not assert a guess."""
    return current()["source"] != "fallback"


def describe() -> str:
    """
    Where you are, or an honest admission that we do not know.

    The fallback used to come back as "Seattle (assumed — no location
    available)", and a model handed that will cheerfully summarise it as
    "You're in Seattle." Stating a city you are not in is worse than saying
    nothing: it is confidently wrong, and it silently poisons anything built
    on top — travel times, weather, "how far is that".
    """
    d = current()
    if d["source"] == "fallback":
        return ("unknown — location services are not available. Allow "
                "Location for Terminal in System Settings, or set NOVA_LAT "
                "and NOVA_LON in .env")
    return d.get("place") or f"{d['lat']:.3f}, {d['lon']:.3f}"


if __name__ == "__main__":
    d = current(force=True)
    print(f"lat/lon : {d['lat']:.4f}, {d['lon']:.4f}")
    print(f"place   : {d.get('place') or '(unknown)'}")
    print(f"source  : {d['source']}")
    if d["source"] == "fallback":
        print("\n⚠️  This is a hardcoded default, not your actual location.")
        print("\n  1. Build the bundled helper (a loose binary cannot get")
        print("     location permission on modern macOS):")
        print("        ./build_whereami.sh")
        print("        ./whereami.app/Contents/MacOS/whereami")
        print("\n  2. Or set it by hand in .env:")
        print("        export NOVA_LAT=47.7623")
        print("        export NOVA_LON=-122.2054")
    elif d["source"] == "ip":
        print("\nCity-level only — this is where your internet connection")
        print("appears to be, which can be a different city entirely.")
        print("For a real fix:  ./build_whereami.sh")
