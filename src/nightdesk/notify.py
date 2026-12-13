"""Internal alerts. Residents never see this text.

Pushover fires for a new ticket (see tickets.py), a cart add, and a checkout.
If the keys are missing, the desk still saves the notification row and continues.
"""

from __future__ import annotations

import os

import httpx

from nightdesk.db import connect

PUSHOVER_URL = "https://api.pushover.net/1/messages.json"


def ensure_notifications() -> None:
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notifications (
              id INTEGER PRIMARY KEY,
              person_key TEXT,
              kind TEXT NOT NULL,
              detail TEXT NOT NULL,
              status TEXT NOT NULL,
              created_at TEXT NOT NULL
            )
            """
        )


def push(kind: str, detail: str, person_key: str = "", created_at: str = "") -> str:
    """Send one short alert. Never raises, and never includes the token in the result."""
    from datetime import datetime, timezone

    ensure_notifications()
    user = (os.getenv("PUSHOVER_USER") or "").strip()
    token = (os.getenv("PUSHOVER_TOKEN") or "").strip()
    status = "not configured"
    if user and token:
        try:
            response = httpx.post(
                PUSHOVER_URL,
                data={
                    "user": user,
                    "token": token,
                    "title": f"Harbor and Pine {kind}"[:250],
                    "message": detail.strip()[:1024],
                },
                timeout=8.0,
            )
            status = "sent" if response.status_code == 200 else "not sent"
        except httpx.HTTPError:
            status = "not sent"
    stamp = created_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO notifications (person_key, kind, detail, status, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (person_key, kind, detail.strip()[:500], status, stamp),
        )
    print(f"pushover {kind} -> {status}")
    return status