"""Ticket cap, lockout clock, guest parking, and vendor assignment.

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

from nightdesk.db import allocate_ticket_id, connect, find_tenant, init_db, tenant_profile
from nightdesk.live_tools import everett_temperature
from nightdesk.pdf_reader import lookup_vendor

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"

PACIFIC = ZoneInfo("America/Los_Angeles")
KINDS = ("water", "electrical", "lockout", "parking", "gas", "appliances")
FALLBACK = {
    "water": ("Soundview Plumbing", "(425) 555-0182"),
    "electrical": ("Northsound Electric", "(425) 555-0177"),
    "locksmith": ("Everett Key and Lock", "(425) 555-0190"),
    "office": ("Harbor and Pine Leasing", "(425) 555-0100"),
    "gas": ("Cascade Gas Service", "(425) 555-0164"),
    "appliances": ("Harbor Appliance Care", "(425) 555-0155"),
}


@dataclass
class Decision:
    ok: bool
    created: bool
    ticket_id: int | None
    message: str


def normalize_kind(kind: str) -> str | None:
    text = kind.strip().lower()
    if "water" in text or "plumb" in text or "leak" in text or "toilet" in text or "drain" in text:
        return "water"
    if any(word in text for word in ("electric", "power", "outlet", "spark", "breaker")):
        return "electrical"
    if "gas" in text or "furnace" in text:
        return "gas"
    if any(word in text for word in ("appliance", "stove", "oven", "dish", "micro", "washer", "dryer", "vent")):
        return "appliances"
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


TECHS = {
    "water": "Mina Alvarez",
    "electrical": "Chris Nguyen",
    "gas": "Elena Brooks",
    "lockout": "Samir Shah",
    "appliances": "Jordan Hale",
    "parking": "Front desk",
}


def _packet(section: str):
    if section not in {"water", "electrical", "locksmith", "office"}:
        return None
    try:
        hit = lookup_vendor(section)
    except Exception:
        return None
    if hit.found and hit.name and hit.phone:
        return hit
    return None


def vendor_for(kind: str, emergency: bool) -> tuple[str, str]:
    if kind == "lockout":
        section = "locksmith" if emergency else "office"
    elif kind == "parking":
        section = "office"
    else:
        section = kind
    hit = _packet(section)
    if hit is not None:
        return hit.name, hit.phone
    return FALLBACK.get(section, FALLBACK["office"])


def notify_new_ticket(tenant_id: int, ticket_id: int, kind: str, summary: str) -> None:
    user = (os.getenv("PUSHOVER_USER") or "").strip()
    token = (os.getenv("PUSHOVER_TOKEN") or "").strip()
    if not user or not token:
        print("pushover -> not configured")
        return
    row = tenant_profile(tenant_id)
    name = row["full_name"] if row else "Unknown resident"
    apartment = row["apartment"] if row else "unknown"
    message = (
        f"Ticket {ticket_id}: {kind} for {name}, apartment {apartment}. {summary.strip()}"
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
    init_db()
    canonical = normalize_kind(kind)
    if canonical is None:
        return Decision(False, False, None, "Refused. Tickets must be water, electrical, gas, appliances, lockout, or parking.")
    if recent_count(tenant_id, canonical, now=now) >= 2:
        return Decision(
            False,
            False,
            None,
            f"Refused. This resident already has 2 {canonical} tickets in the last 7 days.",
        )
    vendor_name, vendor_phone = vendor_for(canonical, emergency)
    profile = tenant_profile(tenant_id)
    user_id = profile.get("user_id") if profile else None
    moment = (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat()
    ticket_id = allocate_ticket_id()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO tickets (
              id, tenant_id, user_id, kind, category, emergency, summary, status,
              vendor_name, vendor_phone, technician, cost, created_at, closed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, NULL, ?, NULL)
            """,
            (
                ticket_id,
                tenant_id,
                user_id,
                canonical,
                canonical,
                1 if emergency else 0,
                summary.strip(),
                vendor_name,
                vendor_phone,
                TECHS.get(canonical, "Harbor and Pine"),
                moment,
            ),
        )
    notify_new_ticket(tenant_id, ticket_id, canonical, summary)
    return Decision(True, True, ticket_id, f"Opened {canonical} ticket {ticket_id}. Ticket number {ticket_id}.")


def classify_lockout(now: datetime, temp_f: float | None) -> str:
    local = now.astimezone(PACIFIC)
    night = local.hour >= 19 or local.hour < 7
    if temp_f is None:
        lobby = "Temperature is unavailable, so no lobby instruction was added."
    elif temp_f < 45:
        lobby = "It is below 45 F. Wait in the lobby until someone arrives."
    else:
        lobby = "It is 45 F or warmer, so there is no lobby warning."
    if not night:
        office = _packet("office")
        phone = office.phone if office is not None else FALLBACK["office"][1]
        return (
            f"Daytime lockout. {lobby} Go to Harbor and Pine Leasing, {phone}, "
            "7:00 AM to 7:00 PM. No locksmith is dispatched."
        )
    locksmith = _packet("locksmith")
    name = locksmith.name if locksmith is not None else FALLBACK["locksmith"][0]
    phone = locksmith.phone if locksmith is not None else FALLBACK["locksmith"][1]
    return f"After-hours lockout. {lobby} Locksmith: {name} {phone}."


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
        return "Refused. Tickets must be water, electrical, gas, appliances, lockout, or parking."
    decision = create_ticket(hit.tenant_id, canonical, summary, emergency)
    return prefix + decision.message