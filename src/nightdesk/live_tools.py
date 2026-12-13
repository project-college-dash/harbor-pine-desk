"""Everett weather, nearest major city, and a free web search.

From the project root:
    uv run python src/nightdesk/live_tools.py
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import httpx
from ddgs import DDGS

EVERETT_LAT = 47.9790
EVERETT_LON = -122.2021
LOBBY_BELOW_F = 45.0
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
MAJORS = [
    ("Seattle", 47.6062, -122.3321),
    ("Everett", 47.9790, -122.2021),
    ("Bellevue", 47.6101, -122.2015),
    ("Tacoma", 47.2529, -122.4443),
    ("Spokane", 47.6588, -117.4260),
    ("Portland", 45.5152, -122.6784),
    ("San Francisco", 37.7749, -122.4194),
    ("Los Angeles", 34.0522, -118.2437),
    ("Denver", 39.7392, -104.9903),
    ("Chicago", 41.8781, -87.6298),
    ("Dallas", 32.7767, -96.7970),
    ("Atlanta", 33.7490, -84.3880),
    ("New York", 40.7128, -74.0060),
    ("Boston", 42.3601, -71.0589),
    ("Miami", 25.7617, -80.1918),
    ("Phoenix", 33.4484, -112.0740),
]


@dataclass
class Weather:
    ok: bool
    temp_f: float | None = None
    observed_at: str | None = None
    detail: str = ""


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str


def everett_temperature() -> Weather:
    try:
        response = httpx.get(
            WEATHER_URL,
            params={
                "latitude": EVERETT_LAT,
                "longitude": EVERETT_LON,
                "current": "temperature_2m",
                "temperature_unit": "fahrenheit",
                "timezone": "America/Los_Angeles",
            },
            timeout=10.0,
            follow_redirects=True,
        )
        response.raise_for_status()
        current = response.json()["current"]
        return Weather(
            ok=True,
            temp_f=float(current["temperature_2m"]),
            observed_at=str(current["time"]),
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        return Weather(ok=False, detail=f"{type(exc).__name__}: {exc}")


def lobby_advice(temp_f: float) -> str:
    if temp_f < LOBBY_BELOW_F:
        return "Wait in the lobby until the locksmith arrives. It is below 45 F."
    return "No lobby warning. It is 45 F or warmer."


def _miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def nearest_major_city() -> str:
    try:
        response = httpx.get("https://ipwho.is/", timeout=4.0)
        response.raise_for_status()
        data = response.json()
        if data.get("success") is False:
            return "Everett"
        lat = float(data["latitude"])
        lon = float(data["longitude"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return "Everett"
    name, *_rest = min(MAJORS, key=lambda item: _miles(lat, lon, item[1], item[2]))
    return name


def web_search(query: str, limit: int = 3) -> tuple[list[SearchHit], str | None]:
    try:
        rows = DDGS().text(query, max_results=limit)
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"
    hits: list[SearchHit] = []
    for row in rows[:limit]:
        hits.append(
            SearchHit(
                title=str(row.get("title") or "(no title)"),
                url=str(row.get("href") or row.get("url") or ""),
                snippet=str(row.get("body") or "")[:180],
            )
        )
    if not hits:
        return [], "no results"
    return hits, None


def main() -> None:
    weather = everett_temperature()
    if not weather.ok or weather.temp_f is None:
        raise SystemExit(f"weather failed: {weather.detail}")
    print(
        f"weather -> {weather.temp_f:.1f} F at {weather.observed_at} "
        f"-> {lobby_advice(weather.temp_f)}"
    )
    print(f"city -> {nearest_major_city()}")
    hits, error = web_search("locksmith Everett WA", limit=3)
    if error:
        print(f"search -> unavailable: {error}")
        return
    for hit in hits:
        print(f"search -> {hit.title}")


if __name__ == "__main__":
    main()