"""Stage a short ticket email, then send it.

From the project root:
    uv run python run.py emailer
"""

from __future__ import annotations

import os
import re
import smtplib
import socket
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

import httpx
from dotenv import load_dotenv

from nightdesk.db import connect, init_db, insert_tenant
from nightdesk.tickets import create_ticket, ensure_guest_owner

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

EMAIL_LIMIT = int(os.getenv("NIGHTDESK_EMAIL_LIMIT", "10"))
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
BANNED = ("todo", "tbd", "lorem", "placeholder", "name_mismatch", "as an ai")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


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


def _from_address() -> str:
    return (os.getenv("GMAIL_ADDRESS") or "").strip()


def _manager_address() -> str:
    return (os.getenv("PROPERTY_MANAGER_EMAIL") or "").strip()


def _password() -> str:
    return (os.getenv("GMAIL_APP_PASSWORD") or "").replace(" ", "")


def _brevo_key() -> str:
    return (os.getenv("BREVO_API_KEY") or "").strip()


def _send_allowed() -> bool:
    ensure_outbox()
    today = datetime.now(timezone.utc).date().isoformat()
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS email_usage (
              day TEXT PRIMARY KEY,
              sends INTEGER NOT NULL
            )
            """
        )
        row = conn.execute("SELECT sends FROM email_usage WHERE day = ?", (today,)).fetchone()
    return True if row is None else int(row["sends"]) < EMAIL_LIMIT


def _mark_send() -> None:
    today = datetime.now(timezone.utc).date().isoformat()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO email_usage (day, sends) VALUES (?, 1)
            ON CONFLICT(day) DO UPDATE SET sends = sends + 1
            """,
            (today,),
        )


def _safe_error(exc: Exception) -> str:
    raw = getattr(exc, "smtp_error", None) or exc
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw)
    for secret in (_password(), _from_address(), _manager_address(), _brevo_key()):
        if secret:
            text = text.replace(secret, "the mailbox")
    return " ".join(text.split())[:180]


class _IPv4SMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        address = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4]
        return socket.create_connection(address, timeout)


class _IPv4SMTP_SSL(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        address = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4]
        raw = socket.create_connection(address, timeout)
        context = self.context or ssl.create_default_context()
        return context.wrap_socket(raw, server_hostname=host)


def _brevo_send(to_email: str, subject: str, body: str) -> str:
    key = _brevo_key()
    sender = _from_address()
    if not key or not sender:
        return "Mail is not configured. Nothing was sent."
    if not _send_allowed():
        return "The daily email limit has been reached. Nothing was sent."
    try:
        response = httpx.post(
            BREVO_URL,
            headers={"api-key": key, "accept": "application/json"},
            json={
                "sender": {"name": "Harbor and Pine", "email": sender},
                "to": [{"email": to_email}],
                "subject": subject,
                "textContent": body,
            },
            timeout=20.0,
        )
    except httpx.HTTPError as exc:
        return f"The mail service could not be reached. {_safe_error(exc)} Nothing was sent."
    if response.status_code in (200, 201):
        _mark_send()
        return f"Sent to {to_email}."
    detail = " ".join(response.text.split())[:180]
    for secret in (key, sender):
        detail = detail.replace(secret, "the mailbox")
    return f"The mail service refused the message. {detail} Nothing was sent."


def _gmail_smtp_send(to_email: str, subject: str, body: str) -> str:
    sender = _from_address()
    password = _password()
    if not sender or not password:
        return "Mail is not configured. Nothing was sent."
    if not _send_allowed():
        return "The daily email limit has been reached. Nothing was sent."
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(body)
    last_error = "no response"
    attempts = (
        (_IPv4SMTP, 587, False),
        (_IPv4SMTP_SSL, 465, True),
    )
    for client, port, use_ssl in attempts:
        try:
            if use_ssl:
                smtp = client("smtp.gmail.com", port, timeout=12, context=ssl.create_default_context())
            else:
                smtp = client("smtp.gmail.com", port, timeout=12)
            with smtp:
                smtp.ehlo()
                if not use_ssl:
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
                smtp.login(sender, password)
                smtp.send_message(message, from_addr=sender, to_addrs=[to_email])
            _mark_send()
            return f"Sent to {to_email}."
        except Exception as exc:
            last_error = _safe_error(exc)
    return f"The mail server refused the message. {last_error} Nothing was sent."


def _smtp_send(to_email: str, subject: str, body: str) -> str:
    if _brevo_key():
        return _brevo_send(to_email, subject, body)
    return _gmail_smtp_send(to_email, subject, body)


def send_saved(outbox_id: int) -> str:
    ensure_outbox()
    with connect() as conn:
        row = conn.execute(
            "SELECT to_email, subject, body FROM outbox WHERE id = ?",
            (outbox_id,),
        ).fetchone()
    if row is None:
        return "That staged email is missing. Nothing was sent."
    return _smtp_send(row["to_email"], row["subject"], row["body"])


def send_manager(subject: str, body: str) -> str:
    target = _manager_address()
    if not target:
        return "The property manager address is not configured. Nothing was sent."
    return _smtp_send(target, subject, body)


def visible_email(to_email: str, subject: str, body: str) -> str:
    visible = body.split("\n\nChat snapshot:\n", 1)[0].strip()
    return f"To: {to_email}\nSubject: {subject}\n\n{visible}"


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