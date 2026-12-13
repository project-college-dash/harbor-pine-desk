"""Inventory, cart, leases, sources, and saved searches.

The chat calls these functions. The manager tools call the same functions.
"""

from __future__ import annotations

import math
import random
import re
from datetime import datetime, timezone

from nightdesk.db import connect, init_db, lease_state
from nightdesk.guides import ensure_guide

# code, city, state, building, floor, sqft, beds, baths, rent,
# balcony, parking, laundry, pets, terrace, lobby, mail, rural, lat, lon, home_type
HOMES = [
    ("HAV-12", "Havre", "MT", "Milk River Flats", 1, 780, 2, 1, 740, 1, 1, 1, 1, 0, 0, 1, 1, 48.550, -109.684, "apartment"),
    ("HAV-18", "Havre", "MT", "Milk River House", 1, 1100, 3, 2, 980, 1, 1, 1, 1, 1, 0, 1, 1, 48.545, -109.670, "house"),
    ("CHI-3", "Chinook", "MT", "Bear Paw Condo", 2, 840, 2, 1, 760, 1, 1, 1, 1, 0, 1, 1, 1, 48.590, -109.231, "condo"),
    ("ELY-4", "Ely", "MN", "North Woods House", 1, 860, 2, 1, 890, 0, 1, 1, 1, 0, 0, 1, 1, 47.903, -91.867, "house"),
    ("BOO-8", "Boone", "IA", "High Trestle Lofts", 1, 710, 1, 1, 690, 0, 1, 1, 0, 0, 0, 1, 1, 42.060, -93.880, "apartment"),
    ("CAL-2", "Calais", "ME", "St Croix Rooms", 1, 640, 1, 1, 650, 0, 1, 0, 1, 0, 0, 0, 1, 45.166, -67.242, "apartment"),
    ("MAR-9", "Marfa", "TX", "Highland Courtyard", 1, 900, 2, 1, 980, 1, 1, 1, 1, 1, 0, 1, 1, 30.309, -104.021, "house"),
    ("DIC-3", "Dickinson", "ND", "Prairie Court", 2, 940, 2, 2, 860, 1, 1, 1, 1, 0, 1, 1, 1, 46.879, -102.789, "apartment"),
    ("MCI-6", "Miles City", "MT", "Yellowstone East", 1, 700, 1, 1, 620, 0, 1, 1, 1, 0, 0, 1, 1, 46.408, -105.841, "apartment"),
    ("GLO-1", "Glasgow", "MT", "Milk River East", 1, 680, 1, 1, 580, 0, 1, 0, 1, 0, 0, 0, 1, 48.197, -106.637, "apartment"),
    ("WAU-5", "Waupaca", "WI", "Chain O Lakes", 2, 1000, 2, 2, 1100, 1, 1, 1, 1, 1, 0, 1, 1, 44.358, -89.086, "house"),
    ("RUT-7", "Rutland", "VT", "Marble Court", 3, 880, 2, 1, 1250, 0, 1, 1, 0, 0, 1, 1, 1, 43.611, -72.973, "condo"),
    ("CAR-4", "Carlsbad", "NM", "Pecos Rooms", 1, 760, 2, 1, 820, 0, 1, 1, 1, 0, 0, 1, 1, 32.421, -104.229, "apartment"),
    ("PRE-2", "Prescott", "AZ", "Granite Creek", 2, 990, 2, 2, 1450, 1, 1, 1, 1, 1, 1, 1, 0, 34.540, -112.468, "condo"),
    ("SEA-18", "Seattle", "WA", "Harbor Annex", 4, 760, 1, 1, 2100, 1, 0, 1, 0, 0, 1, 1, 0, 47.606, -122.332, "apartment"),
    ("SEA-22", "Seattle", "WA", "Annex Condo", 6, 890, 2, 2, 2450, 1, 1, 1, 0, 1, 1, 1, 0, 47.615, -122.330, "condo"),
    ("AUS-4", "Austin", "TX", "Barton Rooms", 2, 810, 1, 1, 1650, 1, 1, 1, 1, 0, 1, 1, 0, 30.267, -97.743, "apartment"),
    ("DEN-9", "Denver", "CO", "Platte House", 1, 1200, 3, 2, 2300, 1, 1, 1, 1, 1, 0, 1, 0, 39.739, -104.990, "house"),
    ("NYC-3", "New York", "NY", "Harbor Walk", 8, 620, 1, 1, 3200, 0, 0, 1, 0, 0, 1, 1, 0, 40.713, -74.006, "apartment"),
    ("CHI-6", "Chicago", "IL", "Lake Condo", 11, 900, 2, 2, 2100, 1, 1, 1, 0, 1, 1, 1, 0, 41.878, -87.630, "condo"),
    ("PDX-7", "Portland", "OR", "Hawthorne Flats", 2, 740, 1, 1, 1550, 0, 0, 1, 1, 0, 1, 1, 0, 45.515, -122.678, "apartment"),
    ("BOI-2", "Boise", "ID", "Bench House", 1, 1050, 2, 2, 1400, 1, 1, 1, 1, 1, 0, 1, 0, 43.615, -116.202, "house"),
    ("BIL-4", "Billings", "MT", "Rimrock Flats", 2, 880, 2, 1, 1050, 1, 1, 1, 1, 0, 1, 1, 0, 45.783, -108.501, "apartment"),
    ("BIS-6", "Bismarck", "ND", "Missouri House", 1, 980, 2, 2, 990, 1, 1, 1, 1, 0, 0, 1, 1, 46.808, -100.784, "house"),
    ("SPO-9", "Spokane", "WA", "South Hill Rooms", 3, 800, 2, 1, 1350, 1, 1, 1, 1, 0, 1, 1, 0, 47.659, -117.426, "apartment"),
    ("HEL-1", "Helena", "MT", "Last Chance Condo", 2, 770, 1, 1, 920, 0, 1, 1, 1, 0, 1, 1, 1, 46.589, -112.039, "condo"),
]


def miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _add(conn, table: str, name: str, typedef: str) -> None:
    have = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if name not in have:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typedef}")


def ensure() -> None:
    init_db()
    ensure_guide()
    with connect() as conn:
        for name, typedef in (
            ("city", "TEXT"),
            ("state", "TEXT"),
            ("building", "TEXT"),
            ("balcony", "INTEGER"),
            ("parking_ok", "INTEGER"),
            ("laundry", "INTEGER"),
            ("pets", "INTEGER"),
            ("terrace", "INTEGER"),
            ("lobby", "INTEGER"),
            ("mailroom", "INTEGER"),
            ("rural", "INTEGER"),
            ("status", "TEXT"),
            ("lat", "REAL"),
            ("lon", "REAL"),
            ("home_type", "TEXT"),
        ):
            _add(conn, "apartments", name, typedef)
        conn.execute(
            """
            UPDATE apartments
            SET city = 'Everett', state = 'WA', building = 'Harbor and Pine',
                lat = 47.9790, lon = -122.2021,
                status = COALESCE(NULLIF(status, ''), 'available'),
                home_type = COALESCE(NULLIF(home_type, ''), 'apartment'),
                rural = COALESCE(rural, 0)
            WHERE city IS NULL OR city = ''
            """
        )
        for row in conn.execute("SELECT apartment, plan, balcony FROM apartments").fetchall():
            if row["balcony"] is not None:
                continue
            plan = row["plan"] or ""
            if plan == "2b2b":
                flags = (1, 1, 1, 1, 1, 1, 0)
            elif plan == "2b1b":
                flags = (0, 0, 1, 1, 1, 1, 0)
            else:
                flags = (0, 0, 0, 1, 1, 1, 0)
            conn.execute(
                """
                UPDATE apartments
                SET balcony=?, terrace=?, parking_ok=?, laundry=?, lobby=?, mailroom=?, pets=?
                WHERE apartment=?
                """,
                (*flags, row["apartment"]),
            )
        have = {row["apartment"] for row in conn.execute("SELECT apartment FROM apartments")}
        fresh = []
        for item in HOMES:
            if item[0] in have:
                continue
            public = str(random.randint(100000, 999999))
            fresh.append((public, *item))
        if fresh:
            conn.executemany(
                """
                INSERT INTO apartments (
                  apartment_id, apartment, city, state, building, floor, sqft, bedrooms, bathrooms,
                  rent, lease_term, earliest_start, plan, balcony, parking_ok, laundry, pets,
                  terrace, lobby, mailroom, rural, lat, lon, home_type, status
                ) VALUES (
                  ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '12 months', date('now'), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'available'
                )
                """,
                [
                    (
                        public, code, city, state, building, floor, sqft, beds, baths, rent,
                        home_type, balcony, parking, laundry, pets, terrace, lobby, mail, rural, lat, lon, home_type,
                    )
                    for public, code, city, state, building, floor, sqft, beds, baths, rent,
                    balcony, parking, laundry, pets, terrace, lobby, mail, rural, lat, lon, home_type in fresh
                ],
            )
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS leases (
              lease_id TEXT PRIMARY KEY,
              tenant_id INTEGER,
              user_id TEXT,
              unit_code TEXT,
              building TEXT,
              city TEXT,
              state TEXT,
              start_date TEXT,
              end_date TEXT,
              monthly_rent INTEGER,
              deposit INTEGER,
              status TEXT,
              signed_at TEXT,
              notice_days INTEGER,
              termination_fee INTEGER,
              pets TEXT,
              parking TEXT,
              term_months INTEGER,
              created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS cart (
              id INTEGER PRIMARY KEY,
              person_key TEXT NOT NULL,
              unit_code TEXT NOT NULL,
              added_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chat_turns (
              id INTEGER PRIMARY KEY,
              person_key TEXT NOT NULL,
              role TEXT NOT NULL,
              text TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chat_summaries (
              id INTEGER PRIMARY KEY,
              person_key TEXT NOT NULL,
              summary TEXT NOT NULL,
              period_start TEXT,
              period_end TEXT,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sources (
              url TEXT PRIMARY KEY,
              title TEXT NOT NULL,
              kind TEXT NOT NULL,
              hits INTEGER NOT NULL DEFAULT 0,
              snippet TEXT
            );
            CREATE TABLE IF NOT EXISTS preferences (
              person_key TEXT PRIMARY KEY,
              city TEXT,
              state TEXT,
              beds INTEGER,
              max_rent INTEGER,
              must TEXT,
              radius INTEGER,
              updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS housekeeping_log (
              id INTEGER PRIMARY KEY,
              ran_at TEXT NOT NULL,
              detail TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS suggestions (
              id INTEGER PRIMARY KEY,
              body TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_cart_person ON cart(person_key);
            CREATE INDEX IF NOT EXISTS idx_turns_person ON chat_turns(person_key, created_at);
            CREATE INDEX IF NOT EXISTS idx_lease_tenant ON leases(tenant_id);
            CREATE INDEX IF NOT EXISTS idx_apt_city ON apartments(city);
            """
        )
        _seed_sources(conn)
    from nightdesk.notify import ensure_notifications

    ensure_notifications()


SOURCES = [
    ("https://www.apartments.com/", "Apartments.com", "portal"),
    ("https://www.zillow.com/homes/for_rent/", "Zillow rentals", "portal"),
    ("https://www.realtor.com/apartments/", "Realtor apartments", "portal"),
    ("https://www.rent.com/", "Rent.com", "portal"),
    ("https://www.zumper.com/", "Zumper", "portal"),
    ("https://hotpads.com/", "HotPads", "portal"),
    ("https://www.apartmentlist.com/", "Apartment List", "portal"),
    ("https://www.craigslist.org/", "Craigslist", "portal"),
    ("https://www.redfin.com/rentals", "Redfin rentals", "portal"),
    ("https://www.homes.com/", "Homes.com", "portal"),
    ("https://www.hud.gov/", "HUD", "housing"),
    ("https://www.usda.gov/rural", "USDA rural", "rural"),
    ("https://www.rd.usda.gov/programs-services/single-family-housing-programs", "USDA rural housing", "rural"),
    ("https://nces.ed.gov/ccd/schoolsearch/", "NCES school search", "schools"),
    ("https://www.nps.gov/", "National Park Service", "visit"),
    ("https://api.open-meteo.com/v1/forecast", "Open-Meteo forecast", "weather"),
    ("https://geocoding-api.open-meteo.com/v1/search", "Open-Meteo geocoding", "weather"),
    ("https://www.weather.gov/", "Weather Service", "weather"),
    ("https://data.census.gov/", "Census data", "area"),
    ("https://www.ruralhealthinfo.org/", "Rural health", "rural"),
]


def _seed_sources(conn) -> None:
    for url, title, kind in SOURCES:
        conn.execute(
            """
            INSERT INTO sources (url, title, kind, hits, snippet)
            VALUES (?, ?, ?, 0, '')
            ON CONFLICT(url) DO NOTHING
            """,
            (url, title, kind),
        )


def remember_source(url: str, title: str, kind: str) -> None:
    ensure()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO sources (url, title, kind, hits, snippet)
            VALUES (?, ?, ?, 1, '')
            ON CONFLICT(url) DO UPDATE SET hits = hits + 1, title = excluded.title
            """,
            (url, title, kind),
        )


def source_count() -> int:
    ensure()
    with connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS n FROM sources").fetchone()["n"])


def _occupied() -> set[str]:
    with connect() as conn:
        rows = conn.execute("SELECT apartment, lease_start, lease_end FROM tenants").fetchall()
    taken = set()
    for row in rows:
        if lease_state(row) == "active":
            taken.add("".join(str(row["apartment"]).upper().split()))
    return taken


def _score(row: dict) -> float:
    points = row["bedrooms"] * 2 + row["bathrooms"] * 1.5 + row["sqft"] / 400
    for key in ("balcony", "parking_ok", "laundry", "pets", "terrace", "lobby", "mailroom"):
        points += 1 if row.get(key) else 0
    if row.get("rural"):
        points += 0.4
    return points / max(row["rent"] / 1000, 0.4)


def _walk(row: dict) -> int:
    score = 28 if row.get("rural") else 62
    if row.get("lobby"):
        score += 8
    if row.get("mailroom"):
        score += 4
    if not row.get("parking_ok"):
        score += 6
    return max(10, min(96, score))


def search_homes(
    *,
    origin_lat: float,
    origin_lon: float,
    beds: int,
    max_rent: int,
    must: str,
    radius: float,
    limit: int = 30,
) -> tuple[list[dict], str]:
    """Return up to 30 homes inside the radius, best value first."""
    ensure()
    must_key = {
        "parking": "parking_ok",
        "balcony": "balcony",
        "laundry": "laundry",
        "pets": "pets",
        "terrace": "terrace",
        "lobby": "lobby",
        "mail": "mailroom",
    }.get(must, "")
    home_type = must if must in {"apartment", "condo", "house"} else ""
    with connect() as conn:
        rows = conn.execute("SELECT * FROM apartments").fetchall()
    taken = _occupied()
    pool = []
    for raw in rows:
        row = {key: raw[key] for key in raw.keys()}
        code = str(row["apartment"])
        if "".join(code.upper().split()) in taken:
            continue
        if (row.get("status") or "available") != "available":
            continue
        if row.get("lat") is None or row.get("lon") is None:
            continue
        away = miles(origin_lat, origin_lon, float(row["lat"]), float(row["lon"]))
        if away > radius:
            continue
        row["miles"] = away
        row["code"] = code
        pool.append(row)
    note = ""

    def keep(row: dict, use_must: bool, use_type: bool, use_rent: bool, use_beds: bool) -> bool:
        if use_beds and int(row["bedrooms"]) < beds:
            return False
        if use_rent and int(row["rent"]) > max_rent:
            return False
        if use_type and home_type and row.get("home_type") != home_type:
            return False
        if use_must and must_key and not row.get(must_key):
            return False
        return True

    chosen = [row for row in pool if keep(row, True, True, True, True)]
    if not chosen and pool:
        chosen = [row for row in pool if keep(row, False, False, True, True)]
        note = "Nothing matched every preference inside that radius, so I kept the rent and bedroom limits and dropped the extra preference."
    if not chosen and pool:
        chosen = list(pool)
        note = "Nothing matched the rent and bedroom limits inside that radius, so I am showing the closest available homes instead."
    chosen.sort(key=lambda row: (-_score(row), row["miles"]))
    chosen = chosen[:limit]
    if not chosen:
        return [], "No Harbor and Pine home is inside that radius."
    median = sorted(_score(row) for row in chosen)[len(chosen) // 2]
    results = []
    for row in chosen:
        score = _score(row)
        label = "Steal" if score >= median else "Fair"
        bits = []
        for key, label_text in (
            ("balcony", "balcony"),
            ("terrace", "terrace"),
            ("parking_ok", "parking"),
            ("laundry", "laundry"),
            ("pets", "pets"),
            ("lobby", "lobby"),
            ("mailroom", "mail room"),
        ):
            if row.get(key):
                bits.append(label_text)
        results.append(
            {
                "code": row["code"],
                "city": row.get("city") or "",
                "state": row.get("state") or "",
                "building": row.get("building") or "",
                "floor": row.get("floor") or "",
                "sqft": int(row["sqft"]),
                "bedrooms": int(row["bedrooms"]),
                "bathrooms": int(row["bathrooms"]),
                "rent": int(row["rent"]),
                "miles": round(float(row["miles"]), 1),
                "label": label,
                "walk": _walk(row),
                "home_type": row.get("home_type") or "apartment",
                "amenities": ", ".join(bits) or "basic appliances",
                "rural": int(row.get("rural") or 0),
            }
        )
    return results, note


def line_for(row: dict, index: int) -> str:
    return (
        f"{index}. {row['code']} · {row['city']}, {row['state']} · {row['building']} · floor {row['floor']} · "
        f"{row['home_type']} · {row['bedrooms']} bed / {row['bathrooms']} bath · {row['sqft']} sqft · "
        f"${row['rent']} · {row['label']} · about {row['miles']:.0f} miles · {row['amenities']} · "
        f"walk estimate {row['walk']}"
    )


def save_pref(person_key: str, city: str, state: str, beds: int, max_rent: int, must: str, radius: int) -> None:
    if not person_key:
        return
    ensure()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO preferences (person_key, city, state, beds, max_rent, must, radius, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(person_key) DO UPDATE SET
              city=excluded.city, state=excluded.state, beds=excluded.beds, max_rent=excluded.max_rent,
              must=excluded.must, radius=excluded.radius, updated_at=excluded.updated_at
            """,
            (person_key, city, state, beds, max_rent, must, radius, _now()),
        )


def load_pref(person_key: str) -> dict | None:
    ensure()
    with connect() as conn:
        row = conn.execute("SELECT * FROM preferences WHERE person_key = ?", (person_key,)).fetchone()
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def add_cart(person_key: str, unit_code: str) -> str:
    ensure()
    code = unit_code.strip().upper()
    with connect() as conn:
        have = conn.execute(
            "SELECT id FROM cart WHERE person_key = ? AND upper(unit_code) = ?",
            (person_key, code),
        ).fetchone()
        if have:
            return f"{code} is already on your list."
        count = conn.execute("SELECT COUNT(*) AS n FROM cart WHERE person_key = ?", (person_key,)).fetchone()["n"]
        if int(count) >= 8:
            return "The cart already has 8 homes. Reply drop and a number first."
        home = conn.execute("SELECT city, state, rent FROM apartments WHERE upper(apartment) = ?", (code,)).fetchone()
        if home is None:
            return f"I could not find {code}."
        conn.execute(
            "INSERT INTO cart (person_key, unit_code, added_at) VALUES (?, ?, ?)",
            (person_key, code, _now()),
        )
    from nightdesk.notify import push

    where = f"{home['city']}, {home['state']}" if home else code
    push("interest", f"Cart add {code} in {where} at ${home['rent']}.", person_key)
    return f"Saved {code} on your list."


def cart_rows(person_key: str) -> list[dict]:
    ensure()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT c.unit_code, c.added_at, a.city, a.state, a.rent, a.building
            FROM cart c
            LEFT JOIN apartments a ON upper(a.apartment) = upper(c.unit_code)
            WHERE c.person_key = ?
            ORDER BY c.id
            """,
            (person_key,),
        ).fetchall()
    return [{key: row[key] for key in row.keys()} for row in rows]


def drop_cart(person_key: str, unit_code: str) -> str:
    ensure()
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM cart WHERE person_key = ? AND upper(unit_code) = ?",
            (person_key, unit_code.strip().upper()),
        )
    if cur.rowcount:
        return f"Removed {unit_code.strip().upper()} from the cart."
    return "That home was not on your list."


def clear_unit_from_carts(unit_code: str) -> None:
    ensure()
    with connect() as conn:
        conn.execute("DELETE FROM cart WHERE upper(unit_code) = ?", (unit_code.strip().upper(),))


def mark_status(unit_code: str, status: str) -> None:
    ensure()
    with connect() as conn:
        conn.execute(
            "UPDATE apartments SET status = ? WHERE upper(apartment) = ?",
            (status, unit_code.strip().upper()),
        )


def home_by_code(unit_code: str) -> dict | None:
    ensure()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM apartments WHERE upper(apartment) = ?",
            (unit_code.strip().upper(),),
        ).fetchone()
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def _lease_id(conn) -> str:
    for _ in range(30):
        value = str(random.randint(100000, 999999))
        if conn.execute("SELECT 1 FROM leases WHERE lease_id = ?", (value,)).fetchone() is None:
            return value
    raise RuntimeError("could not allocate a lease id")


def write_lease(
    *,
    tenant_id: int,
    user_id: str | None,
    unit_code: str,
    building: str,
    city: str,
    state: str,
    start_date: str,
    end_date: str,
    monthly_rent: int,
    status: str,
    pets: str = "ask",
    parking: str = "see unit",
) -> str:
    ensure()
    stamp = _now()
    with connect() as conn:
        lease_id = _lease_id(conn)
        conn.execute(
            """
            INSERT INTO leases (
              lease_id, tenant_id, user_id, unit_code, building, city, state,
              start_date, end_date, monthly_rent, deposit, status, signed_at,
              notice_days, termination_fee, pets, parking, term_months, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 20, 0, ?, ?, 12, ?)
            """,
            (
                lease_id, tenant_id, user_id, unit_code, building, city, state,
                start_date, end_date, monthly_rent, monthly_rent, status, stamp,
                pets, parking, stamp,
            ),
        )
    return lease_id


def add_turn(person_key: str, role: str, text: str, created_at: str | None = None) -> None:
    if not person_key or not text.strip():
        return
    ensure()
    with connect() as conn:
        conn.execute(
            "INSERT INTO chat_turns (person_key, role, text, created_at) VALUES (?, ?, ?, ?)",
            (person_key, role, " ".join(text.split())[:500], created_at or _now()),
        )


def unit_pin(city: str, state: str) -> tuple[float, float] | None:
    ensure()
    with connect() as conn:
        row = conn.execute(
            """
            SELECT AVG(lat) AS lat, AVG(lon) AS lon
            FROM apartments
            WHERE lower(city) = ? AND state = ? AND lat IS NOT NULL
            """,
            (city.strip().lower(), state.strip().upper()),
        ).fetchone()
    if row is None or row["lat"] is None:
        return None
    return float(row["lat"]), float(row["lon"])