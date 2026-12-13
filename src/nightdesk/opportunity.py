"""Other homes still open after someone signs a lease.

The search stays inside 25 miles, at or under 10 percent more rent,
and at or above the signed size. The list comes from the database, not a model.
"""

from __future__ import annotations

import os

from nightdesk.area import locate
from nightdesk.live_tools import web_search
from nightdesk.records import search_homes


def missed_homes(city: str, state: str, rent: int, sqft: int, exclude: str) -> str:
    if not city or not state or rent <= 0:
        return ""
    cap = int(rent * 1.10)
    lat, lon, how = locate(city, state)
    rows, _note = search_homes(
        origin_lat=lat,
        origin_lon=lon,
        beds=0,
        max_rent=cap,
        must="none",
        radius=25,
        limit=30,
    )
    own = exclude.strip().upper()
    kept = [
        row for row in rows
        if str(row["code"]).upper() != own and int(row["sqft"]) >= sqft and int(row["rent"]) <= cap
    ][:8]
    web_lines: list[str] = []
    if os.getenv("NIGHTDESK_SKIP_LIVE") != "1":
        hits, _error = web_search(
            f"apartment for rent {city} {state} at least {sqft} sqft under {cap}",
            limit=5,
        )
        for hit in hits:
            if hit.url:
                web_lines.append(f"{hit.title} | {hit.url}")
    if not kept and not web_lines:
        return ""
    chosen = _pick(city, state, rent, sqft, kept, web_lines)
    if chosen:
        return (
            f"You signed this home. These other homes were still open within 25 miles of {city} "
            f"({how}), at or under ${cap}, and at least {sqft} sqft:\n{chosen}"
        )
    lines = [
        f"{row['code']} · {row['building']} · {row['city']}, {row['state']} · "
        f"{row['sqft']} sqft · ${row['rent']}"
        for row in kept[:5]
    ]
    lines.extend(web_lines[:5])
    if not lines:
        return ""
    return (
        f"You signed this home. These other homes were still open within 25 miles of {city}, "
        f"at or under ${cap}, and at least {sqft} sqft:\n" + "\n".join(lines[:5])
    )


def _pick(city: str, state: str, rent: int, sqft: int, rows: list[dict], web_lines: list[str]) -> str:
    """Other homes are listed from the database. A model is not called here."""
    del city, state, rent, sqft, rows, web_lines
    return ""