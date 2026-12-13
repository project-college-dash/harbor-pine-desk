"""Harbor & Pine tenant database.

From the project root:
    uv run python -m nightdesk.db
"""

from __future__ import annotations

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

SEED_TENANTS = [
    ("Ruth Okonkwo", "4B", "(425) 555-0148", "ruth.okonkwo@example.com", "P-12"),
    ("Chris Daley", "2C", "(425) 555-0166", "chris.daley@example.com", None),
    ("Samira Qureshi", "7A", "(425) 555-0133", "samira.qureshi@example.com", "P-3"),
    ("Jordan Hale", "12A", "(425) 555-0194", "jordan.hale@example.com", None),
]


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
        if conn.execute("SELECT COUNT(*) AS n FROM tenants").fetchone()["n"] == 0:
            now = _now()
            conn.executemany(
                """
                INSERT INTO tenants
                  (full_name, apartment, phone, email, parking_spot, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [(*row, now) for row in SEED_TENANTS],
            )
        if conn.execute("SELECT COUNT(*) AS n FROM guest_spots").fetchone()["n"] == 0:
            conn.executemany(
                "INSERT INTO guest_spots (code, available) VALUES (?, 1)",
                [(f"G{i}",) for i in range(1, 11)],
            )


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
    found = Lookup(
        status="matched" if score >= 0.72 else "name_mismatch",
        score=score,
        tenant_id=best["id"],
        full_name=best["full_name"],
        apartment=best["apartment"],
        parking_spot=best["parking_spot"],
    )
    return found


def insert_tenant(full_name: str, apartment: str, phone: str, email: str) -> int:
    init_db()
    apt = _norm_apt(apartment)
    with connect() as conn:
        taken = conn.execute("SELECT apartment FROM tenants").fetchall()
        if any(_norm_apt(row["apartment"]) == apt for row in taken):
            raise ValueError(f"Apartment {apt} is already registered")
        cursor = conn.execute(
            """
            INSERT INTO tenants
              (full_name, apartment, phone, email, parking_spot, created_at)
            VALUES (?, ?, ?, ?, NULL, ?)
            """,
            (full_name.strip(), apt, phone.strip(), email.strip(), _now()),
        )
        return int(cursor.lastrowid)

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
    checks = [
        ("Ruth Okonko", "4b"),
        ("bob smith", "4B"),
        ("Jordan Hale", "12A"),
        ("Alex Kim", "9Z"),
    ]
    print(f"database: {DB_PATH}")
    for name, apartment in checks:
        hit = find_tenant(name, apartment)
        print(
            f"{name!r} {apartment!r} -> {hit.status} "
            f"score={hit.score:.2f} name={hit.full_name} spot={hit.parking_spot}"
        )


if __name__ == "__main__":
    main()