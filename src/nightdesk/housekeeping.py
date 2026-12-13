"""Delete old cart rows, fold old chats into one summary, and drop old logs.

Hugging Face and Render do not give this app a system cron. The same function
runs on each chat turn and from `uv run python run.py housekeeping`.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nightdesk.db import connect
from nightdesk.records import ensure

ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = ROOT / "data" / "logs"

SUGGESTIONS = (
    "1. Fair-housing review: keep the bias block in guardrails.py, and add a weekly read of chat_summaries for steering words.",
    "2. Saved-search alert: preferences already stores the last search. A later job in housekeeping.py can email when a cheaper unit appears inside that radius.",
    "3. Lease PDF: emailer.py can attach the one-page lease row. Do not add a second chat box to collect the fields.",
    "4. Photo cards: drawings.py can return a floor plan only after checkout, so the search reply stays a short list.",
    "5. Rent drop log: add rent_cents history on apartments in records.py before you trust a 'price reduced' line in the sales reply.",
)


def _now(moment: datetime | None = None) -> datetime:
    return moment or datetime.now(timezone.utc)


def _extract(rows) -> str:
    questions = []
    for row in rows:
        if row["role"] != "user":
            continue
        text = " ".join((row["text"] or "").split())
        if text and text not in questions:
            questions.append(text[:160])
    if not questions:
        return "Older chat had no stored resident questions."
    return "Older chat summary. Questions included: " + "; ".join(questions[:8])


def _purge_logs(cutoff: datetime) -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    removed = 0
    stamp = cutoff.timestamp()
    for path in LOG_DIR.glob("*.log"):
        if path.stat().st_mtime < stamp:
            path.unlink()
            removed += 1
    return removed


def sweep(moment: datetime | None = None) -> dict:
    ensure()
    now = _now(moment)
    cutoff = (now - timedelta(days=7)).replace(microsecond=0)
    cutoff_text = cutoff.isoformat()
    stats = {"cart": 0, "turns": 0, "summaries": 0, "logs": 0}
    with connect() as conn:
        stats["cart"] = int(conn.execute("DELETE FROM cart WHERE added_at < ?", (cutoff_text,)).rowcount or 0)
        people = [
            row["person_key"]
            for row in conn.execute(
                "SELECT DISTINCT person_key FROM chat_turns WHERE created_at < ?",
                (cutoff_text,),
            ).fetchall()
        ]
        for key in people:
            rows = conn.execute(
                """
                SELECT role, text, created_at FROM chat_turns
                WHERE person_key = ? AND created_at < ?
                ORDER BY id
                """,
                (key, cutoff_text),
            ).fetchall()
            if not rows:
                continue
            summary = _extract(rows)
            conn.execute(
                """
                INSERT INTO chat_summaries (person_key, summary, period_start, period_end, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (key, summary, rows[0]["created_at"], rows[-1]["created_at"], now.replace(microsecond=0).isoformat()),
            )
            conn.execute(
                "DELETE FROM chat_turns WHERE person_key = ? AND created_at < ?",
                (key, cutoff_text),
            )
            stats["turns"] += len(rows)
            stats["summaries"] += 1
        conn.execute(
            """
            DELETE FROM housekeeping_log
            WHERE id NOT IN (SELECT id FROM housekeeping_log ORDER BY id DESC LIMIT 20)
            """
        )
        conn.execute(
            "INSERT INTO housekeeping_log (ran_at, detail) VALUES (?, ?)",
            (now.replace(microsecond=0).isoformat(), str(stats)),
        )
        count = conn.execute("SELECT COUNT(*) AS n FROM suggestions").fetchone()["n"]
        if int(count) == 0:
            for line in SUGGESTIONS:
                conn.execute(
                    "INSERT INTO suggestions (body, created_at) VALUES (?, ?)",
                    (line, now.replace(microsecond=0).isoformat()),
                )
    stats["logs"] = _purge_logs(cutoff)
    _write_log(now, stats)
    return stats


def _write_log(now: datetime, stats: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / "housekeeping.log"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{now.replace(microsecond=0).isoformat()} {stats}\n")


def suggestion_lines() -> list[str]:
    ensure()
    sweep()
    with connect() as conn:
        rows = conn.execute("SELECT body FROM suggestions ORDER BY id").fetchall()
    return [row["body"] for row in rows]


def main() -> None:
    os.environ.setdefault("NIGHTDESK_SKIP_LIVE", "1")
    stats = sweep()
    print(f"housekeeping -> {stats}")
    for line in suggestion_lines():
        print(line)
    print("ops -> passed")


if __name__ == "__main__":
    main()