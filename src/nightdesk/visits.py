"""One row each time a chat session starts.

Stores the time, the address the host actually saw, the browser, and a city
name when a public address can be looked up. A MAC address is not available
from a website, so that column stays "not available".
"""

from __future__ import annotations

import ipaddress
import os
import re
import threading
from datetime import datetime, timezone

import httpx

from nightdesk.db import connect, init_db

FALLBACK_CITY = "Everett"
_display_lock = threading.Lock()
_display_cities: dict[str, str] = {}


def ensure_visits() -> None:
    init_db()
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS session_visits (
              id INTEGER PRIMARY KEY,
              session_id TEXT NOT NULL,
              seen_at TEXT NOT NULL,
              ip TEXT NOT NULL,
              browser TEXT NOT NULL,
              city TEXT NOT NULL,
              mac TEXT NOT NULL
            )
            """
        )


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _header(request, name: str) -> str:
    headers = getattr(request, "headers", None)
    if headers is None or not hasattr(headers, "get"):
        return ""
    return str(headers.get(name) or "").strip()


def client_ip(request) -> str:
    if request is None:
        return ""
    for name in ("x-forwarded-for", "x-real-ip", "cf-connecting-ip"):
        raw = _header(request, name)
        if raw:
            return raw.split(",")[0].strip()[:80]
    forwarded = _header(request, "forwarded")
    match = re.search(r'for=(?:"\[?)?([0-9a-fA-F:.]+)', forwarded)
    if match:
        return match.group(1)[:80]
    client = getattr(request, "client", None)
    return str(getattr(client, "host", "") or "")[:80]


def _private(ip: str) -> bool:
    try:
        parsed = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return bool(parsed.is_private or parsed.is_loopback or parsed.is_reserved or parsed.is_unspecified)


def city_for(ip: str) -> str:
    """City name only. Empty when the address is local or the lookup fails."""
    if not ip or _private(ip):
        return ""
    try:
        response = httpx.get(f"https://ipwho.is/{ip}", timeout=2.5)
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return ""
    if not payload.get("success"):
        return ""
    return str(payload.get("city") or "").strip()[:80]


def _egress_city() -> str:
    """City of this machine's public address. Empty when live calls are off."""
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return ""
    try:
        response = httpx.get("https://ipwho.is/", timeout=2.5)
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return ""
    if payload.get("success") is False:
        return ""
    return str(payload.get("city") or "").strip()[:80]


def resolve_display_city(request=None) -> str:
    """City for the header only. Never written into the visit row."""
    ip = client_ip(request)
    if ip and not _private(ip):
        found = city_for(ip)
        if found:
            return found
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return FALLBACK_CITY
    return _egress_city() or FALLBACK_CITY


def start_display_lookup(session_id: str, request=None) -> str:
    """Return a city now. A public lookup can replace it when the thread finishes."""
    sid = str(session_id or "")
    with _display_lock:
        cached = _display_cities.get(sid)
    if cached:
        return cached
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        with _display_lock:
            _display_cities[sid] = FALLBACK_CITY
        return FALLBACK_CITY

    def work() -> None:
        name = resolve_display_city(request) or FALLBACK_CITY
        with _display_lock:
            _display_cities[sid] = name

    threading.Thread(target=work, name="nightdesk-where", daemon=True).start()
    return FALLBACK_CITY


def display_city_for(session_id: str) -> str:
    with _display_lock:
        return _display_cities.get(str(session_id or ""), "")


def record_visit(session_id: str, request=None) -> str:
    """Save one visit and return the city name, or an empty string."""
    ensure_visits()
    ip = client_ip(request)
    browser = _header(request, "user-agent")[:240] or "Not available"
    city = city_for(ip)
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO session_visits (session_id, seen_at, ip, browser, city, mac)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (str(session_id or "")[:80], _now(), ip or "Not available", browser, city, "not available"),
        )
    return city


def latest(session_id: str) -> dict:
    ensure_visits()
    with connect() as conn:
        row = conn.execute(
            """
            SELECT session_id, seen_at, ip, browser, city, mac
            FROM session_visits
            WHERE session_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (str(session_id or ""),),
        ).fetchone()
    if row is None:
        return {}
    return {key: row[key] for key in row.keys()}


def main() -> None:
    import os
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.mkdtemp())
    os.environ["NIGHTDESK_DB"] = str(folder / "visits.db")
    import nightdesk.db as db

    db.DB_PATH = folder / "visits.db"

    class _Headers(dict):
        pass

    class _Request:
        headers = _Headers({"user-agent": "test-browser", "x-forwarded-for": "127.0.0.1"})
        client = None

    city = record_visit("visit-session-1", _Request())
    row = latest("visit-session-1")
    if city != "":
        raise SystemExit(f"FAILED local address should not invent a city {city}")
    if row.get("mac") != "not available" or row.get("browser") != "test-browser":
        raise SystemExit(f"FAILED visit row {row}")
    if row.get("city") != "":
        raise SystemExit(f"FAILED visit city was invented {row.get('city')}")
    os.environ["NIGHTDESK_SKIP_LIVE"] = "1"
    shown = start_display_lookup("visit-session-1", _Request())
    if shown != "Everett" or display_city_for("visit-session-1") != "Everett":
        raise SystemExit(f"FAILED header city {shown}")
    again = latest("visit-session-1")
    if again.get("city") != "":
        raise SystemExit("FAILED display lookup wrote a visit city")
    print("pass -> local visit stored without a fake city")
    print("pass -> header still shows Everett")
    print("visits -> passed")


if __name__ == "__main__":
    main()
