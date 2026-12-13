"""Nearby restaurants, groceries, and malls.

OpenStreetMap Overpass is free and needs no key. It sorts by distance.
Google Maps MCP is not used. That server bills Geocoding, Places, and Routes.
Serper is a search key, not a model. It only adds real result links.
"""

from __future__ import annotations

import math
import os

import httpx

OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)


def _kind(text: str) -> str:
    lowered = text.lower()
    if "mall" in lowered:
        return "mall"
    if "groc" in lowered or "supermarket" in lowered:
        return "grocery"
    if "pharm" in lowered:
        return "pharmacy"
    if "park" in lowered and "parking" not in lowered:
        return "park"
    return "restaurant"


def _filters(kind: str, lat: float, lon: float) -> str:
    radius = 8000 if kind == "mall" else 3500
    if kind == "grocery":
        tags = ('node["shop"="supermarket"]', 'node["shop"="grocery"]')
    elif kind == "mall":
        tags = ('node["shop"="mall"]', 'way["shop"="mall"]')
    elif kind == "park":
        tags = ('node["leisure"="park"]',)
    elif kind == "pharmacy":
        tags = ('node["amenity"="pharmacy"]',)
    else:
        tags = ('node["amenity"="restaurant"]', 'node["amenity"="cafe"]')
    body = "".join(f"{tag}(around:{radius},{lat},{lon});" for tag in tags)
    return f"[out:json][timeout:12];({body});out center 20;"


def _miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def _point(element: dict) -> tuple[float, float] | None:
    if "lat" in element and "lon" in element:
        return float(element["lat"]), float(element["lon"])
    center = element.get("center") or {}
    if "lat" in center and "lon" in center:
        return float(center["lat"]), float(center["lon"])
    return None


def nearby(lat: float, lon: float, kind: str) -> list[dict]:
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return []
    query = _filters(kind, lat, lon)
    headers = {"User-Agent": "HarborAndPineDesk/1.0 (apartment desk)"}
    payload = None
    for url in OVERPASS_URLS:
        try:
            response = httpx.post(url, data={"data": query}, headers=headers, timeout=12.0)
            response.raise_for_status()
            payload = response.json()
            break
        except (httpx.HTTPError, ValueError):
            continue
    if not payload:
        return []
    rows = []
    for element in payload.get("elements") or []:
        point = _point(element)
        tags = element.get("tags") or {}
        name = str(tags.get("name") or "").strip()
        if point is None or not name:
            continue
        rows.append({"name": name, "miles": _miles(lat, lon, point[0], point[1])})
    rows.sort(key=lambda row: row["miles"])
    return rows[:5]


def serper_links(query: str, limit: int = 3) -> list[str]:
    key = (os.getenv("SERPER_API_KEY") or "").strip()
    if not key or os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return []
    try:
        response = httpx.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": key, "Content-Type": "application/json"},
            json={"q": query, "num": limit},
            timeout=12.0,
        )
        response.raise_for_status()
        organic = response.json().get("organic") or []
    except (httpx.HTTPError, ValueError, TypeError):
        return []
    links = []
    for item in organic:
        url = str(item.get("link") or "").strip()
        title = str(item.get("title") or "").strip()
        if url.startswith("http"):
            links.append(f"{title} {url}".strip())
    return links[:limit]


def nearby_text(text: str, city: str, state: str, lat: float, lon: float) -> str:
    kind = _kind(text)
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return (
            f"I can look up restaurants, grocery stores, and shopping malls near {city}, {state}. "
            "OpenStreetMap supplies the distance. Google Maps is not used because that API is billed."
        )
    rows = nearby(lat, lon, kind)
    if not rows:
        return f"I could not read OpenStreetMap for {kind} places near {city}, {state} this time. Ask again in a moment."
    lines = [f"Nearest {kind} places to {city}, {state}, by distance:"]
    for index, row in enumerate(rows, 1):
        lines.append(f"{index}. {row['name']} · {row['miles']:.1f} miles")
    links = serper_links(f"{kind} near {city} {state}")
    if links:
        lines.append("Search results:")
        lines.extend(links)
    return "\n".join(lines)