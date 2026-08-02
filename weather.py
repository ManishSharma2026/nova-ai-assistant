"""
weather.py — conditions, with no API key and no account.

Open-Meteo is free for non-commercial use and needs no signup, which makes it
the right choice here: one less credential to manage, one less thing to expire.

Coordinates come from location.py, which asks macOS where you are. Setting
NOVA_LAT / NOVA_LON still overrides everything if you want it fixed.

    export NOVA_LAT=47.6062
    export NOVA_LON=-122.3321      # optional; otherwise detected
"""

from __future__ import annotations

import os
import time

import requests

UNITS = os.getenv("NOVA_TEMP_UNIT", "fahrenheit")

# WMO weather codes -> plain English
CODES = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
    45: "foggy", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
    80: "light showers", 81: "showers", 82: "heavy showers",
    85: "snow showers", 86: "heavy snow showers",
    95: "thunderstorms", 96: "thunderstorms with hail", 99: "severe thunderstorms",
}

_cache: dict = {}
_cache_at = 0.0
CACHE_SECONDS = 900        # 15 min; weather does not move faster than that


def _where() -> tuple[float, float, str]:
    """
    Ask location.py, but never let a location failure become a weather
    failure — falling back to a plausible guess beats returning nothing.
    """
    try:
        import location

        d = location.current()
        return d["lat"], d["lon"], d.get("place", "")
    except Exception:
        return (float(os.getenv("NOVA_LAT", "47.6062")),
                float(os.getenv("NOVA_LON", "-122.3321")), "")


def current() -> dict:
    global _cache, _cache_at

    if _cache and time.time() - _cache_at < CACHE_SECONDS:
        return _cache

    lat, lon, place = _where()

    try:
        r = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat, "longitude": lon,
                "current": "temperature_2m,apparent_temperature,weather_code,is_day",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "temperature_unit": UNITS,
                "wind_speed_unit": "mph",
                "timezone": "auto",
                "forecast_days": 1,
            },
            timeout=10,
        )
        r.raise_for_status()
        d = r.json()
    except Exception as e:
        return {"error": str(e)}

    cur = d.get("current", {}) or {}
    day = d.get("daily", {}) or {}
    code = int(cur.get("weather_code", 0))

    _cache = {
        "temp": round(cur.get("temperature_2m", 0)),
        "feels": round(cur.get("apparent_temperature", 0)),
        "code": code,
        "text": CODES.get(code, "unknown"),
        "is_day": bool(cur.get("is_day", 1)),
        "high": round((day.get("temperature_2m_max") or [0])[0]),
        "low": round((day.get("temperature_2m_min") or [0])[0]),
        "rain_chance": (day.get("precipitation_probability_max") or [0])[0],
        "unit": "F" if UNITS == "fahrenheit" else "C",
        "place": place,
    }
    _cache_at = time.time()
    return _cache


def summary() -> str:
    w = current()
    if "error" in w:
        return f"Could not get the weather: {w['error']}"
    s = f"{w['temp']}°{w['unit']} and {w['text']}, high {w['high']} low {w['low']}"
    if w["rain_chance"] >= 30:
        s += f", {w['rain_chance']}% chance of rain"
    return s


if __name__ == "__main__":
    print(summary())
    print(current())
