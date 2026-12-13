"""Count free-model calls and drop rows older than one hour.

One row is one call. The table name is llm_names.
A chat turn is not a clock, so the hourly Pushover runs on the first
turn after the hour changes. Hugging Face and Render do not give this app cron.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from nightdesk.db import connect

THRESHOLD = 5


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _stamp(moment: datetime | None = None) -> str:
    return (moment or _now()).isoformat()


def _hour(moment: datetime | None = None) -> str:
    return (moment or _now()).strftime("%Y-%m-%dT%H")


def ensure() -> None:
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_names (
              id INTEGER PRIMARY KEY,
              model TEXT NOT NULL,
              ok INTEGER NOT NULL,
              throttled INTEGER NOT NULL,
              created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_alerts (
              model TEXT NOT NULL,
              hour_key TEXT NOT NULL,
              PRIMARY KEY (model, hour_key)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_meta (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_names_time ON llm_names(created_at)")


def note_call(model: str, *, ok: bool, throttled: bool = False) -> None:
    """Add one call for this model. An error also counts as a failure."""
    ensure()
    name = (model or "unknown").strip()[:120]
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO llm_names (model, ok, throttled, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (name, 1 if ok else 0, 1 if throttled else 0, _stamp()),
        )


def _cutoff() -> str:
    return _stamp(_now() - timedelta(hours=1))


def _rows_since(cutoff: str) -> list:
    ensure()
    with connect() as conn:
        return conn.execute(
            """
            SELECT model,
                   COUNT(*) AS calls,
                   SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END) AS errors,
                   SUM(throttled) AS throttled
            FROM llm_names
            WHERE created_at >= ?
            GROUP BY model
            ORDER BY calls DESC, model
            """,
            (cutoff,),
        ).fetchall()


def _purge(cutoff: str) -> int:
    ensure()
    with connect() as conn:
        deleted = int(conn.execute("DELETE FROM llm_names WHERE created_at < ?", (cutoff,)).rowcount or 0)
        conn.execute("DELETE FROM llm_alerts WHERE hour_key < ?", (_hour(_now() - timedelta(hours=1)),))
    return deleted


def _meta(key: str) -> str:
    ensure()
    with connect() as conn:
        row = conn.execute("SELECT value FROM llm_meta WHERE key = ?", (key,)).fetchone()
    return "" if row is None else str(row["value"])


def _set_meta(key: str, value: str) -> None:
    ensure()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO llm_meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def _ranked(rows, field: str, limit: int = 10) -> str:
    ordered = sorted(rows, key=lambda row: (-int(row[field] or 0), str(row["model"])))
    lines = []
    for row in ordered[:limit]:
        count = int(row[field] or 0)
        if count <= 0:
            continue
        lines.append(f"{row['model']} {count}")
    return ", ".join(lines) if lines else "none"


def report() -> str:
    rows = _rows_since(_cutoff())
    calls = sum(int(row["calls"] or 0) for row in rows)
    errors = sum(int(row["errors"] or 0) for row in rows)
    lines = [
        f"Total calls made to llm = {calls}",
        f"Total llm calls errored out = {errors}",
    ]
    if rows:
        lines.append("By model, last hour:")
        for row in rows[:10]:
            lines.append(
                f"- {row['model']}: calls {int(row['calls'])}, "
                f"errors {int(row['errors'] or 0)}, throttled {int(row['throttled'] or 0)}"
            )
    else:
        lines.append("No model calls are stored for the last hour.")
    return "\n".join(lines)


def _digest_text(rows) -> str:
    return (
        "Harbor and Pine model stats, last hour.\n"
        f"Top 10 by calls: {_ranked(rows, 'calls')}\n"
        f"Top 10 by errors: {_ranked(rows, 'errors')}"
    )


def _alert_text(model: str, errors: int, throttled: int, rows) -> str:
    return (
        f"{model} has {errors + throttled} failures in the last hour "
        f"({errors} errors, {throttled} throttled).\n"
        + _digest_text(rows)
    )


def tick() -> str:
    """Delete rows older than one hour, then alert once per hour and on a bad model."""
    ensure()
    now = _now()
    hour = _hour(now)
    cutoff = _stamp(now - timedelta(hours=1))
    rows = _rows_since(cutoff)
    note = ""
    last = _meta("digest_hour")
    if last != hour:
        if last and rows:
            from nightdesk.notify import push

            push("llm-hour", _digest_text(rows)[:900])
            note = "Sent the hourly model stats."
        _set_meta("digest_hour", hour)
    for row in rows:
        errors = int(row["errors"] or 0)
        throttled = int(row["throttled"] or 0)
        if errors + throttled < THRESHOLD:
            continue
        model = str(row["model"])
        with connect() as conn:
            seen = conn.execute(
                "SELECT 1 FROM llm_alerts WHERE model = ? AND hour_key = ?",
                (model, hour),
            ).fetchone()
            if seen:
                continue
            conn.execute(
                "INSERT INTO llm_alerts (model, hour_key) VALUES (?, ?)",
                (model, hour),
            )
        from nightdesk.notify import push

        push("llm-errors", _alert_text(model, errors, throttled, rows)[:900])
        note = f"Warned about {model}."
    _purge(cutoff)
    return note