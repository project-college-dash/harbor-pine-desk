"""Harbor & Pine tenant database.

From the project root:
    uv run python -m nightdesk.db
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "data" / "nightdesk.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
  id INTEGER PRIMARY KEY,
  full_name TEXT NOT NULL,
  apartment TEXT NOT NULL UNIQUE,
  phone TEXT NOT NULL,
  email TEXT NOT NULL,
  parking_spot TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS guest_spots (
  code TEXT PRIMARY KEY,
  available INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  emergency INTEGER NOT NULL,
  summary TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY (tenant_id) REFERENCES tenants(id)
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) AS n FROM guest_spots").fetchone()["n"] == 0:
            conn.executemany(
                "INSERT INTO guest_spots (code, available) VALUES (?, 1)",
                [(f"G{i}",) for i in range(1, 11)],
            )
        _ensure_name_columns(conn)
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


def _norm_apt(apartment: str) -> str:
    return "".join(apartment.upper().split())


def _norm_name(name: str) -> str:
    return " ".join(name.lower().split())


def _score(typed: str, stored: str) -> float:
    return SequenceMatcher(None, _norm_name(typed), _norm_name(stored)).ratio()


@dataclass
class Lookup:
    status: str
    score: float
    tenant_id: int | None = None
    full_name: str | None = None
    apartment: str | None = None
    parking_spot: str | None = None


def _ensure_name_columns(conn: sqlite3.Connection) -> None:
    names = {row["name"] for row in conn.execute("PRAGMA table_info(tenants)")}
    if "first_name" not in names:
        conn.execute("ALTER TABLE tenants ADD COLUMN first_name TEXT")
    if "last_name" not in names:
        conn.execute("ALTER TABLE tenants ADD COLUMN last_name TEXT")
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


def _name_key(value: str) -> str:
    return " ".join((value or "").casefold().split())


def find_tenant(name: str, apartment: str) -> Lookup:
    init_db()
    apt = _norm_apt(apartment)
    with connect() as conn:
        rows = conn.execute("SELECT * FROM tenants").fetchall()
    same_apt = [row for row in rows if _norm_apt(row["apartment"]) == apt]
    if not same_apt:
        return Lookup(status="unknown", score=0.0)
    best = max(same_apt, key=lambda row: _score(name, row["full_name"]))
    score = _score(name, best["full_name"])
    return Lookup(
        status="matched" if score >= 0.72 else "name_mismatch",
        score=score,
        tenant_id=best["id"],
        full_name=best["full_name"],
        apartment=best["apartment"],
        parking_spot=best["parking_spot"],
    )


def insert_tenant(full_name: str, apartment: str, phone: str, email: str) -> int:
    init_db()
    parts = full_name.strip().split(None, 1)
    first = parts[0] if parts else ""
    last = parts[1] if len(parts) > 1 else ""
    apt = _norm_apt(apartment)
    with connect() as conn:
        rows = conn.execute(
            "SELECT full_name, first_name, last_name, apartment FROM tenants"
        ).fetchall()
        for row in rows:
            same_name = _name_key(row["first_name"] or "") == _name_key(first) and _name_key(
                row["last_name"] or ""
            ) == _name_key(last)
            if same_name and first and last:
                raise ValueError(
                    f"{row['full_name']} is already registered in apartment {row['apartment']}."
                )
        if any(_norm_apt(row["apartment"]) == apt for row in rows):
            raise ValueError(f"Apartment {apt} is already registered")
        cursor = conn.execute(
            """
            INSERT INTO tenants
              (full_name, apartment, phone, email, parking_spot, created_at, first_name, last_name)
            VALUES (?, ?, ?, ?, NULL, ?, ?, ?)
            """,
            (full_name.strip(), apt, phone.strip(), email.strip(), _now(), first, last),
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
    for row in rows:
        same_name = _name_key(row["first_name"] or "") == _name_key(first) and _name_key(
            row["last_name"] or ""
        ) == _name_key(last)
        same_apt = _norm_apt(row["apartment"]) == apt
        if same_name and same_apt:
            return Identity("matched", int(row["id"]), None, row["full_name"])
    for row in rows:
        same_name = _name_key(row["first_name"] or "") == _name_key(first) and _name_key(
            row["last_name"] or ""
        ) == _name_key(last)
        if same_name:
            return Identity("other_apartment", int(row["id"]), row["apartment"], row["full_name"])
    for row in rows:
        if _norm_apt(row["apartment"]) == apt:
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
        row = conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
        if row is None:
            return None
        return {key: row[key] for key in row.keys()}


def main() -> None:
    init_db()
    with connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]
    print(f"database: {DB_PATH}")
    print(f"tenants: {count}")


if __name__ == "__main__":
    main()