"""Ticket cap, lockout clock, and guest parking.

From the project root:
    uv run python src/nightdesk/tickets.py
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv

from nightdesk.db import connect, find_tenant, init_db
from nightdesk.live_tools import everett_temperature
from nightdesk.pdf_reader import lookup_vendor

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"

PACIFIC = ZoneInfo("America/Los_Angeles")
KINDS = ("water", "electrical", "lockout", "parking")


@dataclass
class Decision:
    ok: bool
    created: bool
    ticket_id: int | None
    message: str


def normalize_kind(kind: str) -> str | None:
    text = kind.strip().lower()
    if "water" in text or "plumb" in text or "leak" in text:
        return "water"
    if "electric" in text or "power" in text:
        return "electrical"
    if "lock" in text or "key" in text:
        return "lockout"
    if "park" in text:
        return "parking"
    return None


def ensure_guest_owner() -> None:
    init_db()
    with connect() as conn:
        names = {row["name"] for row in conn.execute("PRAGMA table_info(guest_spots)")}
        if "tenant_id" not in names:
            conn.execute("ALTER TABLE guest_spots ADD COLUMN tenant_id INTEGER")


def recent_count(tenant_id: int, kind: str, *, now: datetime | None = None) -> int:
    moment = now or datetime.now(timezone.utc)
    cutoff = (moment - timedelta(days=7)).isoformat()
    with connect() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS n FROM tickets
            WHERE tenant_id = ? AND kind = ? AND created_at >= ?
            """,
            (tenant_id, kind, cutoff),
        ).fetchone()
    return int(row["n"])

def notify_new_ticket(tenant_id: int, ticket_id: int, kind: str, summary: str) -> None:
    user = (os.getenv("PUSHOVER_USER") or "").strip()
    token = (os.getenv("PUSHOVER_TOKEN") or "").strip()
    if not user or not token:
        print("pushover -> not configured")
        return
    with connect() as conn:
        row = conn.execute(
            "SELECT full_name, apartment FROM tenants WHERE id = ?",
            (tenant_id,),
        ).fetchone()
    name = row["full_name"] if row else "Unknown resident"
    apartment = row["apartment"] if row else "unknown"
    message = (
        f"Ticket {ticket_id}: {kind} for {name}, apartment {apartment}. "
        f"{summary.strip()}"
    )[:1024]
    try:
        response = httpx.post(
            PUSHOVER_URL,
            data={"user": user, "token": token, "title": f"Harbor and Pine ticket {ticket_id}", "message": message},
            timeout=10.0,
        )
    except httpx.HTTPError:
        print("pushover -> not sent")
        return
    print("pushover -> sent" if response.status_code == 200 else "pushover -> not sent")


def create_ticket(
    tenant_id: int,
    kind: str,
    summary: str,
    emergency: bool,
    *,
    now: datetime | None = None,
) -> Decision:
    canonical = normalize_kind(kind)
    if canonical is None:
        return Decision(False, False, None, "Refused. Tickets must be water, electrical, lockout, or parking.")
    if recent_count(tenant_id, canonical, now=now) >= 2:
        return Decision(
            False,
            False,
            None,
            f"Refused. This resident already has 2 {canonical} tickets in the last 7 days.",
        )
    moment = (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat()
    with connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO tickets (tenant_id, kind, emergency, summary, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (tenant_id, canonical, 1 if emergency else 0, summary.strip(), moment),
        )
        ticket_id = int(cursor.lastrowid)
    notify_new_ticket(tenant_id, ticket_id, canonical, summary)
    return Decision(True, True, ticket_id, f"Opened {canonical} ticket {ticket_id}.")


def classify_lockout(now: datetime, temp_f: float | None) -> str:
    local = now.astimezone(PACIFIC)
    night = local.hour >= 19 or local.hour < 7
    if not night:
        office = lookup_vendor("office")
        phone = office.phone if office.found else "the office"
        return (
            f"Daytime lockout. Go to Harbor and Pine Leasing, {phone}, "
            "7:00 AM to 7:00 PM. No locksmith is dispatched."
        )
    locksmith = lookup_vendor("locksmith")
    if not locksmith.found or not locksmith.name or not locksmith.phone:
        return "After-hours lockout, but the locksmith section is missing from the packet."
    if temp_f is None:
        lobby = "Temperature is unavailable, so no lobby instruction was added."
    elif temp_f < 40:
        lobby = "Wait in the lobby until the locksmith arrives. It is below 40 F."
    else:
        lobby = "No lobby warning. It is 40 F or warmer."
    return f"After-hours lockout. {lobby} Locksmith: {locksmith.name} {locksmith.phone}."


def assign_parking(name: str, apartment: str) -> Decision:
    ensure_guest_owner()
    hit = find_tenant(name, apartment)
    if hit.status != "matched" or hit.tenant_id is None:
        return Decision(False, False, None, "Refused. Verify the resident before assigning parking.")
    if hit.parking_spot:
        return Decision(
            True,
            False,
            None,
            f"{hit.full_name} already has assigned spot {hit.parking_spot}. No new ticket.",
        )
    with connect() as conn:
        held = conn.execute(
            "SELECT code FROM guest_spots WHERE tenant_id = ?",
            (hit.tenant_id,),
        ).fetchone()
    if held:
        return Decision(
            True,
            False,
            None,
            f"{hit.full_name} already has guest spot {held['code']}. No new ticket.",
        )
    if recent_count(hit.tenant_id, "parking") >= 2:
        return Decision(False, False, None, "Refused. This resident already has 2 parking tickets in the last 7 days.")
    with connect() as conn:
        spot = conn.execute(
            """
            SELECT code FROM guest_spots
            WHERE available = 1
            ORDER BY length(code), code
            LIMIT 1
            """
        ).fetchone()
        if spot is None:
            return Decision(False, False, None, "Refused. All 10 guest spots are taken.")
        code = str(spot["code"])
        conn.execute(
            "UPDATE guest_spots SET available = 0, tenant_id = ? WHERE code = ?",
            (hit.tenant_id, code),
        )
    decision = create_ticket(hit.tenant_id, "parking", f"Assigned guest spot {code}.", False)
    if not decision.created:
        with connect() as conn:
            conn.execute(
                "UPDATE guest_spots SET available = 1, tenant_id = NULL WHERE code = ?",
                (code,),
            )
        return decision
    return Decision(
        True,
        True,
        decision.ticket_id,
        f"Assigned guest spot {code}. {decision.message}",
    )


def file_request(name: str, apartment: str, kind: str, summary: str) -> str:
    """Used by the manager. Re-checks the resident instead of trusting an id from the model."""
    canonical = normalize_kind(kind)
    if canonical == "parking":
        return assign_parking(name, apartment).message
    hit = find_tenant(name, apartment)
    if hit.status != "matched" or hit.tenant_id is None:
        return "Refused. Verify the resident before opening a ticket."
    emergency = False
    prefix = ""
    if canonical == "lockout":
        weather = everett_temperature()
        temp = weather.temp_f if weather.ok else None
        prefix = classify_lockout(datetime.now(PACIFIC), temp) + " "
        local = datetime.now(PACIFIC)
        emergency = local.hour >= 19 or local.hour < 7
    if canonical is None:
        return "Refused. Tickets must be water, electrical, lockout, or parking."
    decision = create_ticket(hit.tenant_id, canonical, summary, emergency)
    return prefix + decision.message