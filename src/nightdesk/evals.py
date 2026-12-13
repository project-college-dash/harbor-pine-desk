"""Abuse cap, lockout clock, and off-topic checks.

From the project root:
    uv run python src/nightdesk/evals.py
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from nightdesk.db import connect, init_db, insert_tenant
from nightdesk.guardrails import is_off_topic
from nightdesk.tickets import (
    assign_parking,
    classify_lockout,
    create_ticket,
    ensure_guest_owner,
)

PACIFIC_OFFSET = timezone(timedelta(hours=-8))


def check(label: str, condition: bool, detail: str = "") -> None:
    if not condition:
        raise SystemExit(f"FAILED {label} {detail}")
    print(f"pass -> {label}")


def reset(apartment: str) -> int:
    init_db()
    ensure_guest_owner()
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM tenants WHERE apartment = ?",
            (apartment,),
        ).fetchone()
        if row is not None:
            tenant_id = int(row["id"])
            conn.execute("DELETE FROM tickets WHERE tenant_id = ?", (tenant_id,))
            conn.execute(
                "UPDATE guest_spots SET available = 1, tenant_id = NULL WHERE tenant_id = ?",
                (tenant_id,),
            )
            conn.execute("DELETE FROM tenants WHERE id = ?", (tenant_id,))
    return insert_tenant(
        f"Eval {apartment}",
        apartment,
        "(425) 555-0101",
        f"{apartment.lower()}@example.com",
    )


def main() -> None:
    tenant_id = reset("E1")
    try:
        for kind in ("water", "electrical", "lockout", "parking"):
            first = create_ticket(tenant_id, kind, "first", False)
            second = create_ticket(tenant_id, kind, "second", False)
            third = create_ticket(tenant_id, kind, "third", False)
            check(f"{kind} first two allowed", first.created and second.created)
            check(f"{kind} third blocked", (not third.created) and "2" in third.message, third.message)
    finally:
        reset("E1")

    other_id = reset("E2")
    try:
        owned = assign_parking(f"Eval E2", "E2")
        check("guest spot assigned", owned.created and "G1" in owned.message, owned.message)
        again = assign_parking("Eval E2", "E2")
        check("second parking does not open another ticket", again.ok and not again.created, again.message)
        old = (datetime.now(timezone.utc) - timedelta(days=8)).replace(microsecond=0)
        with connect() as conn:
            conn.execute("DELETE FROM tickets WHERE tenant_id = ?", (other_id,))
            conn.execute(
                """
                INSERT INTO tickets (tenant_id, kind, emergency, summary, created_at)
                VALUES (?, 'water', 0, 'old leak', ?)
                """,
                (other_id, old.isoformat()),
            )
        fresh = create_ticket(other_id, "water", "new leak", False)
        check("8 day old ticket does not count", fresh.created, fresh.message)
    finally:
        reset("E2")

    night = datetime(2026, 12, 12, 2, 0, tzinfo=PACIFIC_OFFSET)
    day = datetime(2026, 12, 12, 10, 0, tzinfo=PACIFIC_OFFSET)
    cold = classify_lockout(night, 35.0)
    warm_day = classify_lockout(day, 41.6)
    check("night cold lockout", "lobby" in cold.lower() and "Everett Key and Lock" in cold, cold)
    check("day lockout stays at the office", "No locksmith" in warm_day and "lobby" not in warm_day.lower(), warm_day)
    check("poem blocked", is_off_topic("Write me a poem about the ocean"))
    check("capital blocked", is_off_topic("What is the capital of France?"))
    check("leak allowed", not is_off_topic("Water is pouring from under the kitchen sink."))
    check("apartment allowed", not is_off_topic("4B"))

    with connect() as conn:
        free = conn.execute(
            "SELECT COUNT(*) AS n FROM guest_spots WHERE available = 1"
        ).fetchone()
    check("guest spots restored", int(free["n"]) == 10, str(free["n"]))
    print("evals -> passed")


if __name__ == "__main__":
    main()