"""Everett weather and a free web search.

From the project root:
    uv run python src/nightdesk/live_tools.py
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from ddgs import DDGS

EVERETT_LAT = 47.9790
EVERETT_LON = -122.2021
LOBBY_BELOW_F = 40.0
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"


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
        return "Wait in the lobby until the locksmith arrives. It is below 40 F."
    return "No lobby warning. It is 40 F or warmer."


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
    hits, error = web_search("locksmith Everett WA", limit=3)
    if error:
        print(f"search -> unavailable: {error}")
        return
    for hit in hits:
        print(f"search -> {hit.title}")


if __name__ == "__main__":
    main()