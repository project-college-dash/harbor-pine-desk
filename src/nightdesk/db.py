"""Harbor and Pine records.

From the project root:
    uv run python -m nightdesk.db
"""

from __future__ import annotations

import os
import random
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "data" / "nightdesk.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
  id INTEGER PRIMARY KEY,
  user_id TEXT UNIQUE,
  full_name TEXT NOT NULL,
  first_name TEXT,
  last_name TEXT,
  apartment TEXT NOT NULL,
  phone TEXT NOT NULL,
  email TEXT NOT NULL,
  parking_spot TEXT,
  lease_start TEXT,
  lease_end TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS guest_spots (
  code TEXT PRIMARY KEY,
  available INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  user_id TEXT,
  kind TEXT NOT NULL,
  category TEXT,
  emergency INTEGER NOT NULL,
  summary TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  vendor_name TEXT,
  vendor_phone TEXT,
  technician TEXT,
  cost TEXT,
  created_at TEXT NOT NULL,
  closed_at TEXT,
  FOREIGN KEY (tenant_id) REFERENCES tenants(id)
);

CREATE TABLE IF NOT EXISTS apartments (
  apartment_id TEXT PRIMARY KEY,
  apartment TEXT NOT NULL UNIQUE,
  floor INTEGER NOT NULL,
  sqft INTEGER NOT NULL,
  bedrooms INTEGER NOT NULL,
  bathrooms INTEGER NOT NULL,
  rent INTEGER NOT NULL,
  lease_term TEXT NOT NULL,
  earliest_start TEXT NOT NULL,
  plan TEXT NOT NULL
);
"""

UNITS = [
    ("201", 2, 1180, 2, 2, 2680, "2b2b"),
    ("305", 3, 1210, 2, 2, 2740, "2b2b"),
    ("412", 4, 1150, 2, 2, 2620, "2b2b"),
    ("508", 5, 1240, 2, 2, 2810, "2b2b"),
    ("614", 6, 1195, 2, 2, 2710, "2b2b"),
    ("106", 1, 940, 2, 1, 2140, "2b1b"),
    ("218", 2, 965, 2, 1, 2190, "2b1b"),
    ("324", 3, 910, 2, 1, 2090, "2b1b"),
    ("407", 4, 980, 2, 1, 2240, "2b1b"),
    ("519", 5, 955, 2, 1, 2175, "2b1b"),
    ("103", 1, 640, 1, 1, 1695, "1b1b"),
    ("209", 2, 670, 1, 1, 1745, "1b1b"),
    ("311", 3, 655, 1, 1, 1720, "1b1b"),
    ("416", 4, 690, 1, 1, 1790, "1b1b"),
    ("522", 5, 680, 1, 1, 1760, "1b1b"),
]


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _today() -> str:
    return date.today().isoformat()


def _next_month() -> str:
    today = date.today()
    year = today.year + (1 if today.month == 12 else 0)
    month = 1 if today.month == 12 else today.month + 1
    return date(year, month, 1).isoformat()


def _add_column(conn: sqlite3.Connection, table: str, name: str, typedef: str) -> bool:
    have = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if name in have:
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typedef}")
    return True


def _foreign_keys_off(conn: sqlite3.Connection) -> None:
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    if int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) != 0:
        raise RuntimeError("could not pause foreign key checks")


def _repair_renamed_parent(conn: sqlite3.Connection) -> None:
    """SQLite retargets child keys when tenants is renamed, even if checks are off."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tickets'"
    ).fetchone()
    broken = row is not None and row[0] is not None and "tenants_old" in row[0]
    leftover = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'tenants_old'"
    ).fetchone()
    if not broken and leftover is None:
        return
    _foreign_keys_off(conn)
    if broken:
        cols = [item[1] for item in conn.execute("PRAGMA table_info(tickets)")]
        conn.execute("ALTER TABLE tickets RENAME TO tickets_fix")
        conn.execute(
            """
            CREATE TABLE tickets (
              id INTEGER PRIMARY KEY,
              tenant_id INTEGER NOT NULL,
              user_id TEXT,
              kind TEXT NOT NULL,
              category TEXT,
              emergency INTEGER NOT NULL,
              summary TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'open',
              vendor_name TEXT,
              vendor_phone TEXT,
              technician TEXT,
              cost TEXT,
              created_at TEXT NOT NULL,
              closed_at TEXT,
              FOREIGN KEY (tenant_id) REFERENCES tenants(id)
            )
            """
        )
        wanted = [
            "id", "tenant_id", "user_id", "kind", "category", "emergency", "summary",
            "status", "vendor_name", "vendor_phone", "technician", "cost", "created_at", "closed_at",
        ]
        have = [name for name in wanted if name in cols]
        names = ", ".join(have)
        conn.execute(f"INSERT INTO tickets ({names}) SELECT {names} FROM tickets_fix")
        conn.execute("DROP TABLE tickets_fix")
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'tenants_old'"
    ).fetchone():
        conn.execute("DROP TABLE tenants_old")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")


def _relax_apartment_unique(conn: sqlite3.Connection) -> None:
    needs = False
    for idx in conn.execute("PRAGMA index_list('tenants')"):
        if int(idx["unique"] or 0) != 1:
            continue
        index_name = str(idx["name"])
        if not re.fullmatch(r"[A-Za-z0-9_]+", index_name):
            continue
        info = list(conn.execute(f"PRAGMA index_info('{index_name}')"))
        cols = [row[2] for row in info]
        if cols == ["apartment"]:
            needs = True
            break
    if not needs:
        return
    _foreign_keys_off(conn)
    conn.execute("ALTER TABLE tenants RENAME TO tenants_old")
    conn.execute(
        """
        CREATE TABLE tenants (
          id INTEGER PRIMARY KEY,
          user_id TEXT UNIQUE,
          full_name TEXT NOT NULL,
          first_name TEXT,
          last_name TEXT,
          apartment TEXT NOT NULL,
          phone TEXT NOT NULL,
          email TEXT NOT NULL,
          parking_spot TEXT,
          lease_start TEXT,
          lease_end TEXT,
          created_at TEXT NOT NULL
        )
        """
    )
    old_cols = {row[1] for row in conn.execute("PRAGMA table_info(tenants_old)")}
    wanted = [
        "id", "user_id", "full_name", "first_name", "last_name", "apartment",
        "phone", "email", "parking_spot", "lease_start", "lease_end", "created_at",
    ]
    have = [name for name in wanted if name in old_cols]
    quoted = ", ".join(have)
    conn.execute(f"INSERT INTO tenants ({quoted}) SELECT {quoted} FROM tenants_old")
    conn.execute("DROP TABLE tenants_old")
    _repair_renamed_parent(conn)
    conn.execute("PRAGMA foreign_keys = ON")


def _public_id(conn: sqlite3.Connection, table: str, column: str) -> str:
    for _ in range(30):
        value = str(random.randint(100000, 999999))
        row = conn.execute(
            f"SELECT 1 FROM {table} WHERE {column} = ?",
            (value,),
        ).fetchone()
        if row is None:
            return value
    raise RuntimeError("could not allocate an id")


def _ticket_id(conn: sqlite3.Connection) -> int:
    for _ in range(30):
        value = random.randint(100000, 999999)
        row = conn.execute("SELECT 1 FROM tickets WHERE id = ?", (value,)).fetchone()
        if row is None:
            return value
    raise RuntimeError("could not allocate a ticket id")


def init_db() -> None:
    with connect() as conn:
        _repair_renamed_parent(conn)
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) AS n FROM guest_spots").fetchone()["n"] == 0:
            conn.executemany(
                "INSERT INTO guest_spots (code, available) VALUES (?, 1)",
                [(f"G{i}",) for i in range(1, 11)],
            )
        added_lease = _add_column(conn, "tenants", "lease_start", "TEXT")
        for name, typedef in (
            ("user_id", "TEXT"),
            ("first_name", "TEXT"),
            ("last_name", "TEXT"),
            ("lease_end", "TEXT"),
        ):
            _add_column(conn, "tenants", name, typedef)
        if added_lease:
            today = _today()
            end = (date.today() + timedelta(days=365)).isoformat()
            conn.execute(
                """
                UPDATE tenants
                SET lease_start = COALESCE(substr(created_at, 1, 10), ?),
                    lease_end = ?
                WHERE lease_start IS NULL OR lease_start = ''
                """,
                (today, end),
            )
        _relax_apartment_unique(conn)
        for name, typedef in (
            ("user_id", "TEXT"),
            ("category", "TEXT"),
            ("status", "TEXT"),
            ("vendor_name", "TEXT"),
            ("vendor_phone", "TEXT"),
            ("technician", "TEXT"),
            ("cost", "TEXT"),
            ("closed_at", "TEXT"),
        ):
            _add_column(conn, "tickets", name, typedef)
        _ensure_name_columns(conn)
        _ensure_user_ids(conn)
        if conn.execute("SELECT COUNT(*) AS n FROM apartments").fetchone()["n"] == 0:
            start = _next_month()
            seen: set[str] = set()
            rows = []
            for apt, floor, sqft, beds, baths, rent, plan in UNITS:
                public = _public_id(conn, "apartments", "apartment_id")
                while public in seen:
                    public = str(random.randint(100000, 999999))
                seen.add(public)
                rows.append((public, apt, floor, sqft, beds, baths, rent, start, plan))
            conn.executemany(
                """
                INSERT INTO apartments (
                  apartment_id, apartment, floor, sqft, bedrooms, bathrooms,
                  rent, lease_term, earliest_start, plan
                ) VALUES (?, ?, ?, ?, ?, ?, ?, '12 months', ?, ?)
                """,
                rows,
            )
        if os.getenv("NIGHTDESK_RESET") == "1":
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "outbox" in tables:
                conn.execute("DELETE FROM outbox")
            conn.execute("DELETE FROM tickets")
            conn.execute("DELETE FROM tenants")
            columns = [row[1] for row in conn.execute("PRAGMA table_info(guest_spots)")]
            if "tenant_id" in columns:
                conn.execute("UPDATE guest_spots SET available = 1, tenant_id = NULL")
            else:
                conn.execute("UPDATE guest_spots SET available = 1")


def _ensure_name_columns(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT id, full_name, first_name FROM tenants").fetchall()
    for row in rows:
        if row["first_name"]:
            continue
        parts = (row["full_name"] or "").split(None, 1)
        first = parts[0] if parts else ""
        last = parts[1] if len(parts) > 1 else ""
        conn.execute(
            "UPDATE tenants SET first_name = ?, last_name = ? WHERE id = ?",
            (first, last, row["id"]),
        )


def _ensure_user_ids(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT id, user_id FROM tenants").fetchall()
    for row in rows:
        if row["user_id"]:
            continue
        conn.execute(
            "UPDATE tenants SET user_id = ? WHERE id = ?",
            (_public_id(conn, "tenants", "user_id"), row["id"]),
        )


def _norm_apt(apartment: str) -> str:
    return "".join(apartment.upper().split())


def _norm_name(name: str) -> str:
    return " ".join(name.lower().split())


def _name_key(value: str) -> str:
    return " ".join((value or "").casefold().split())


def _score(typed: str, stored: str) -> float:
    return SequenceMatcher(None, _norm_name(typed), _norm_name(stored)).ratio()


def lease_state(row: sqlite3.Row | dict) -> str:
    start = (row["lease_start"] or "").strip()
    end = (row["lease_end"] or "").strip()
    if not start:
        return "interest"
    if end and end < _today():
        return "expired"
    return "active"


@dataclass
class Lookup:
    status: str
    score: float
    tenant_id: int | None = None
    full_name: str | None = None
    apartment: str | None = None
    parking_spot: str | None = None


def find_tenant(name: str, apartment: str) -> Lookup:
    init_db()
    apt = _norm_apt(apartment)
    with connect() as conn:
        rows = conn.execute("SELECT * FROM tenants").fetchall()
    same_apt = [row for row in rows if _norm_apt(row["apartment"]) == apt]
    if not same_apt:
        return Lookup(status="unknown", score=0.0)
    ranked = sorted(same_apt, key=lambda row: _score(name, row["full_name"]), reverse=True)
    best = ranked[0]
    strong = [row for row in ranked if _score(name, row["full_name"]) >= 0.72]
    active = [row for row in strong if lease_state(row) == "active"]
    if active:
        best = active[0]
    score = _score(name, best["full_name"])
    return Lookup(
        status="matched" if score >= 0.72 else "name_mismatch",
        score=score,
        tenant_id=best["id"],
        full_name=best["full_name"],
        apartment=best["apartment"],
        parking_spot=best["parking_spot"],
    )


def _same_person(row: sqlite3.Row, first: str, last: str) -> bool:
    return _name_key(row["first_name"] or "") == _name_key(first) and _name_key(row["last_name"] or "") == _name_key(last)


def open_interest_count(first: str, last: str) -> int:
    init_db()
    with connect() as conn:
        rows = conn.execute("SELECT * FROM tenants").fetchall()
    return sum(1 for row in rows if _same_person(row, first, last) and lease_state(row) == "interest")


def insert_tenant(
    full_name: str,
    apartment: str,
    phone: str,
    email: str,
    *,
    lease: str = "active",
) -> int:
    init_db()
    parts = full_name.strip().split(None, 1)
    first = parts[0] if parts else ""
    last = parts[1] if len(parts) > 1 else ""
    apt = _norm_apt(apartment)
    if lease == "interest":
        start, end = None, None
    else:
        start, end = _today(), (date.today() + timedelta(days=365)).isoformat()
    with connect() as conn:
        rows = conn.execute("SELECT * FROM tenants").fetchall()
        for row in rows:
            if not _same_person(row, first, last) or not first or not last:
                continue
            state = lease_state(row)
            if lease == "interest" and state == "interest":
                raise ValueError(
                    f"{row['full_name']} already has an open interest in apartment {row['apartment']}."
                )
            if lease != "interest" and state == "active":
                raise ValueError(
                    f"{row['full_name']} is already registered in apartment {row['apartment']}."
                )
        if lease != "interest":
            for row in rows:
                if _norm_apt(row["apartment"]) == apt and lease_state(row) == "active":
                    raise ValueError(f"Apartment {apt} is already registered")
        user_id = _public_id(conn, "tenants", "user_id")
        cursor = conn.execute(
            """
            INSERT INTO tenants (
              user_id, full_name, apartment, phone, email, parking_spot,
              created_at, first_name, last_name, lease_start, lease_end
            ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
            """,
            (user_id, full_name.strip(), apt, phone.strip(), email.strip(), _now(), first, last, start, end),
        )
        return int(cursor.lastrowid)


@dataclass
class Identity:
    status: str
    tenant_id: int | None = None
    other_apartment: str | None = None
    full_name: str | None = None


def lookup_identity(first: str, last: str, apartment: str) -> Identity:
    init_db()
    apt = _norm_apt(apartment)
    with connect() as conn:
        rows = conn.execute("SELECT * FROM tenants").fetchall()
    same = [row for row in rows if _same_person(row, first, last) and _norm_apt(row["apartment"]) == apt]
    active = [row for row in same if lease_state(row) == "active"]
    if active:
        row = active[-1]
        return Identity("matched", int(row["id"]), None, row["full_name"])
    expired = [row for row in same if lease_state(row) == "expired"]
    if expired:
        row = expired[-1]
        return Identity("expired", int(row["id"]), None, row["full_name"])
    for row in rows:
        if _same_person(row, first, last) and lease_state(row) == "active":
            return Identity("other_apartment", int(row["id"]), row["apartment"], row["full_name"])
    for row in rows:
        if _norm_apt(row["apartment"]) == apt and lease_state(row) == "active":
            return Identity("apartment_taken", int(row["id"]), row["apartment"], row["full_name"])
    return Identity("unknown")


def tenant_profile(tenant_id: int) -> dict | None:
    init_db()
    with connect() as conn:
        row = conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
        if row is None:
            return None
        return {key: row[key] for key in row.keys()}


def update_contact(tenant_id: int, *, phone: str | None = None, email: str | None = None) -> dict | None:
    init_db()
    with connect() as conn:
        if phone is not None:
            conn.execute("UPDATE tenants SET phone = ? WHERE id = ?", (phone.strip(), tenant_id))
        if email is not None:
            conn.execute("UPDATE tenants SET email = ? WHERE id = ?", (email.strip(), tenant_id))
    return tenant_profile(tenant_id)


def available_units(plan: str | None = None) -> list[dict]:
    init_db()
    today = _today()
    with connect() as conn:
        taken = {
            _norm_apt(row["apartment"])
            for row in conn.execute(
                "SELECT apartment, lease_start, lease_end FROM tenants"
            ).fetchall()
            if (row["lease_start"] or "").strip() and (not row["lease_end"] or row["lease_end"] >= today)
        }
        rows = conn.execute(
            "SELECT * FROM apartments ORDER BY bedrooms DESC, bathrooms DESC, apartment"
        ).fetchall()
    units = []
    for row in rows:
        if _norm_apt(row["apartment"]) in taken:
            continue
        if plan is not None and row["plan"] != plan:
            continue
        units.append({key: row[key] for key in row.keys()})
    return units


def unit_by_number(apartment: str) -> dict | None:
    init_db()
    apt = _norm_apt(apartment)
    for row in available_units():
        if _norm_apt(row["apartment"]) == apt:
            return row
    return None


def tickets_for(tenant_id: int) -> list[dict]:
    init_db()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, created_at, category, kind, status FROM tickets
            WHERE tenant_id = ? ORDER BY created_at DESC, id DESC
            """,
            (tenant_id,),
        ).fetchall()
    return [{key: row[key] for key in row.keys()} for row in rows]


def ticket_detail(tenant_id: int, ticket_id: int) -> dict | None:
    init_db()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM tickets WHERE id = ? AND tenant_id = ?",
            (ticket_id, tenant_id),
        ).fetchone()
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def allocate_ticket_id() -> int:
    init_db()
    with connect() as conn:
        return _ticket_id(conn)


def main() -> None:
    init_db()
    with connect() as conn:
        tenants = conn.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]
        homes = conn.execute("SELECT COUNT(*) FROM apartments").fetchone()[0]
    print(f"database: {DB_PATH}")
    print(f"tenants: {tenants}")
    print(f"apartments: {homes}")
    print(f"available: {len(available_units())}")


if __name__ == "__main__":
    main()