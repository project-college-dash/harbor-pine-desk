"""Stage a short ticket email. Never send it.

From the project root:
    uv run python run.py emailer
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from nightdesk.db import connect, init_db, insert_tenant
from nightdesk.tickets import create_ticket, ensure_guest_owner

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
BANNED = ("todo", "tbd", "lorem", "placeholder", "name_mismatch", "as an ai")


@dataclass
class Staged:
    ok: bool
    outbox_id: int | None
    message: str


def ensure_outbox() -> None:
    init_db()
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outbox (
              id INTEGER PRIMARY KEY,
              ticket_id INTEGER NOT NULL,
              to_email TEXT NOT NULL,
              subject TEXT NOT NULL,
              body TEXT NOT NULL,
              created_at TEXT NOT NULL
            )
            """
        )


def choose_email(stored: str | None, typed: str | None) -> str | None:
    picked = (typed or "").strip() or (stored or "").strip()
    return picked or None


def email_problems(to_email: str, subject: str, body: str, ticket_id: int, apartment: str) -> list[str]:
    problems: list[str] = []
    if EMAIL_RE.fullmatch(to_email.strip()) is None:
        problems.append("recipient is not an email address")
    blob = f"{subject}\n{body}"
    lowered = blob.lower()
    if any(mark in lowered for mark in BANNED):
        problems.append("banned wording")
    if any(mark in blob for mark in "[]{}"):
        problems.append("placeholder brackets")
    if str(ticket_id) not in subject and str(ticket_id) not in body:
        problems.append("missing ticket number")
    if apartment.upper() not in body.upper():
        problems.append("missing apartment")
    if len(body.split()) > 120:
        problems.append("too long")
    return problems


def render_email(full_name: str, apartment: str, ticket_id: int, summary: str, next_step: str) -> tuple[str, str]:
    subject = f"Harbor and Pine ticket {ticket_id}"
    body = (
        f"Hello {full_name},\n\n"
        f"Ticket {ticket_id} is open for apartment {apartment}.\n"
        f"Problem: {summary.strip()}\n"
        f"Next step: {next_step.strip()}\n\n"
        "Harbor and Pine Leasing\n"
        "(425) 555-0100"
    )
    return subject, body


def stage_email(
    full_name: str,
    apartment: str,
    ticket_id: int,
    stored_email: str | None,
    typed_email: str | None,
    summary: str,
    next_step: str,
    transcript: str = "",
    note: str = "",
) -> Staged:
    ensure_outbox()
    recipient = choose_email(stored_email, typed_email)
    if recipient is None:
        return Staged(False, None, "Ask the resident for an email address. Nothing was staged.")
    subject, body = render_email(full_name, apartment, ticket_id, summary, next_step)
    problems = email_problems(recipient, subject, body, ticket_id, apartment)
    if problems:
        return Staged(False, None, "Refused. " + ", ".join(problems) + ". Nothing was staged.")
    if any(mark in note.lower() for mark in BANNED) or any(mark in note for mark in "[]{}"):
        return Staged(False, None, "Refused. The free-text note has a placeholder. Nothing was staged.")
    if note.strip():
        body = body + "\n\nNote:\n" + note.strip()
    if transcript.strip():
        body = body + "\n\nChat snapshot:\n" + transcript.strip()
    created_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO outbox (ticket_id, to_email, subject, body, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (ticket_id, recipient, subject, body, created_at),
        )
        outbox_id = int(cursor.lastrowid)
    return Staged(
        True,
        outbox_id,
        f"Staged email {outbox_id} to {recipient} for ticket {ticket_id}. Not sent.",
    )


def deliver(outbox_id: int) -> str:
    ensure_outbox()
    with connect() as conn:
        row = conn.execute("SELECT id FROM outbox WHERE id = ?", (outbox_id,)).fetchone()
    if row is None:
        return f"Outbox {outbox_id} does not exist. Not sent."
    return f"Outbox {outbox_id} is only stored. Not sent."


def reset(apartment: str) -> int:
    ensure_outbox()
    ensure_guest_owner()
    with connect() as conn:
        row = conn.execute("SELECT id FROM tenants WHERE apartment = ?", (apartment,)).fetchone()
        if row is not None:
            tenant_id = int(row["id"])
            conn.execute(
                "DELETE FROM outbox WHERE ticket_id IN (SELECT id FROM tickets WHERE tenant_id = ?)",
                (tenant_id,),
            )
            conn.execute("DELETE FROM tickets WHERE tenant_id = ?", (tenant_id,))
            conn.execute("DELETE FROM tenants WHERE id = ?", (tenant_id,))
    return insert_tenant("Eval Email", apartment, "(425) 555-0102", "eval.email@example.com")


def main() -> None:
    def check(label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            raise SystemExit(f"FAILED {label} {detail}")
        print(f"pass -> {label}")

    tenant_id = reset("E3")
    try:
        opened = create_ticket(tenant_id, "water", "Water is pouring from under the kitchen sink.", False)
        check("practice ticket opened", opened.created and opened.ticket_id is not None, opened.message)
        ticket_id = int(opened.ticket_id or 0)
        staged = stage_email(
            "Eval Email",
            "E3",
            ticket_id,
            "eval.email@example.com",
            None,
            "Water is pouring from under the kitchen sink.",
            "Soundview Plumbing, (425) 555-0182",
        )
        check("email staged and not sent", staged.ok and "Not sent" in staged.message, staged.message)
        missing = stage_email("Eval Email", "E3", ticket_id, None, None, "leak", "call the plumber")
        check("missing address asks instead", (not missing.ok) and "Ask the resident" in missing.message, missing.message)
        bad = email_problems(
            "eval.email@example.com",
            "Harbor and Pine ticket [TICKET]",
            "Hello [NAME], your TODO update is ready.",
            ticket_id,
            "E3",
        )
        check("placeholder email blocked", "placeholder brackets" in bad and "banned wording" in bad, str(bad))
        check("delivery stays off", "Not sent" in deliver(int(staged.outbox_id or 0)))
    finally:
        reset("E3")
    print("email -> passed")


if __name__ == "__main__":
    main()