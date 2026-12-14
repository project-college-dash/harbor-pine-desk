"""Store model, tool, and agent runs, and answer the stats command.

One row in llm_calls is one model attempt. One row in run_events is one
tool or agent step. Rows older than 10 days are deleted. Hugging Face and
Render do not give this app cron, so the chat calls retain() for that job.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from nightdesk.db import connect

THRESHOLD = 5
KEEP_DAYS = 10
KNOWN_CLIENTS = ("google_client", "nvidia_client", "openrouter_client")
SLOW_MS = 8000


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
            CREATE TABLE IF NOT EXISTS llm_calls (
              id INTEGER PRIMARY KEY,
              client TEXT NOT NULL,
              upstream TEXT NOT NULL,
              task TEXT NOT NULL,
              ok INTEGER NOT NULL,
              throttled INTEGER NOT NULL,
              status_code INTEGER NOT NULL,
              transport TEXT NOT NULL,
              tokens INTEGER NOT NULL,
              latency_ms INTEGER NOT NULL,
              created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS run_events (
              id INTEGER PRIMARY KEY,
              kind TEXT NOT NULL,
              name TEXT NOT NULL,
              created_at TEXT NOT NULL
            )
            """
        )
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
        conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_calls_time ON llm_calls(created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_calls_client ON llm_calls(client, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_run_events_time ON run_events(created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_names_time ON llm_names(created_at)")


def _classify(ok: bool, throttled: bool, status: int | None) -> tuple[int, int, int]:
    """Return status, success flag, throttled flag from the HTTP result."""
    code = int(status or 0)
    if code <= 0:
        code = 429 if throttled else (200 if ok else 500)
    if 200 <= code < 300:
        return code, 1, 0
    if code == 429:
        return code, 0, 1
    return code, 0, 1 if throttled or code == 429 else 0


def note_call(
    model: str,
    *,
    ok: bool,
    throttled: bool = False,
    status: int | None = None,
    transport: str = "http",
    tokens: int = 0,
    latency_ms: int = 0,
    task: str = "",
    upstream: str = "",
) -> None:
    """Store one model attempt. A 200-series status is a success."""
    ensure()
    client = (model or "unknown").strip()[:120]
    code, success, limited = _classify(ok, throttled, status)
    wire = "sse" if (transport or "").lower() == "sse" else "http"
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO llm_calls (
              client, upstream, task, ok, throttled, status_code, transport, tokens, latency_ms, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                client,
                (upstream or "")[:160],
                (task or "")[:80],
                success,
                limited,
                code,
                wire,
                max(0, int(tokens or 0)),
                max(0, int(latency_ms or 0)),
                _stamp(),
            ),
        )
        conn.execute(
            """
            INSERT INTO llm_names (model, ok, throttled, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (client, success, limited, _stamp()),
        )


def note_run(kind: str, name: str) -> None:
    """Store one tool or agent step. A failure here must not break the chat."""
    try:
        ensure()
        label = "agent" if kind == "agent" else "tool"
        with connect() as conn:
            conn.execute(
                "INSERT INTO run_events (kind, name, created_at) VALUES (?, ?, ?)",
                (label, (name or "call")[:80], _stamp()),
            )
    except Exception:
        return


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


def retain() -> int:
    """Drop trace rows older than 10 days.

    There is no cron on Hugging Face or Render. The chat calls this on a
    turn and on stats. Each run deletes only rows past the 10-day window.
    """
    ensure()
    now = _now()
    cutoff = _stamp(now - timedelta(days=KEEP_DAYS))
    with connect() as conn:
        deleted = int(conn.execute("DELETE FROM llm_calls WHERE created_at < ?", (cutoff,)).rowcount or 0)
        deleted += int(conn.execute("DELETE FROM run_events WHERE created_at < ?", (cutoff,)).rowcount or 0)
        deleted += int(conn.execute("DELETE FROM llm_names WHERE created_at < ?", (cutoff,)).rowcount or 0)
        conn.execute("DELETE FROM llm_alerts WHERE hour_key < ?", (_hour(now - timedelta(days=KEEP_DAYS)),))
    _set_meta("trace_purge_at", _stamp(now))
    return deleted


def _calls_since(cutoff: str) -> list:
    ensure()
    with connect() as conn:
        return conn.execute(
            """
            SELECT client, upstream, ok, throttled, status_code, transport, tokens, latency_ms
            FROM llm_calls
            WHERE created_at >= ?
            """,
            (cutoff,),
        ).fetchall()


def _runs_since(cutoff: str) -> list:
    ensure()
    with connect() as conn:
        return conn.execute(
            """
            SELECT kind, name, COUNT(*) AS n
            FROM run_events
            WHERE created_at >= ?
            GROUP BY kind, name
            ORDER BY n DESC, name
            """,
            (cutoff,),
        ).fetchall()


def _hour_groups(cutoff: str) -> list:
    ensure()
    with connect() as conn:
        return conn.execute(
            """
            SELECT client AS model,
                   COUNT(*) AS calls,
                   SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END) AS errors,
                   SUM(throttled) AS throttled
            FROM llm_calls
            WHERE created_at >= ?
            GROUP BY client
            ORDER BY calls DESC, client
            """,
            (cutoff,),
        ).fetchall()


def _seconds(ms: int) -> str:
    value = ms / 1000
    text = f"{value:.1f}" if value >= 10 else f"{value:.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _codes(bucket: dict[int, int], prefix: str) -> str:
    parts = [f"{prefix}{code} {bucket[code]}" for code in sorted(bucket) if bucket[code]]
    return ", ".join(parts)


def _p95(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]


def _health(calls: int, errors: int, throttled: int) -> str:
    if calls <= 0:
        return "Health: no traffic in this window."
    rate = errors / calls
    if rate >= 0.5:
        return "Health: failing. Half or more of the model calls errored."
    if rate >= 0.2 or throttled >= THRESHOLD:
        return "Health: degraded. Errors or throttles are high enough to watch."
    return "Health: healthy. The error rate is under 20%."


def report(days: int | None = None) -> str:
    """Last hour when days is omitted. stats 5 passes days=5."""
    retain()
    now = _now()
    if days is None:
        cutoff = _stamp(now - timedelta(hours=1))
        label = "last hour"
        window_hours = 1
    else:
        span = max(1, min(int(days), KEEP_DAYS))
        cutoff = _stamp(now - timedelta(days=span))
        label = f"last {span} day" if span == 1 else f"last {span} days"
        window_hours = span * 24
    rows = _calls_since(cutoff)
    runs = _runs_since(cutoff)
    grouped: dict[str, dict] = {
        name: {
            "calls": 0,
            "success": 0,
            "errors": 0,
            "throttled": 0,
            "tokens": 0,
            "latency_ms": 0,
            "http": {},
            "sse": {},
            "upstream": {},
        }
        for name in KNOWN_CLIENTS
    }
    latencies: list[int] = []
    for row in rows:
        client = str(row["client"] or "unknown")
        item = grouped.setdefault(
            client,
            {
                "calls": 0,
                "success": 0,
                "errors": 0,
                "throttled": 0,
                "tokens": 0,
                "latency_ms": 0,
                "http": {},
                "sse": {},
                "upstream": {},
            },
        )
        item["calls"] += 1
        if int(row["ok"] or 0):
            item["success"] += 1
        else:
            item["errors"] += 1
        if int(row["throttled"] or 0):
            item["throttled"] += 1
        item["tokens"] += int(row["tokens"] or 0)
        waited = int(row["latency_ms"] or 0)
        item["latency_ms"] += waited
        latencies.append(waited)
        code = int(row["status_code"] or 0)
        wire = "sse" if row["transport"] == "sse" else "http"
        item[wire][code] = item[wire].get(code, 0) + 1
        upstream = str(row["upstream"] or "").strip()
        if upstream:
            item["upstream"][upstream] = item["upstream"].get(upstream, 0) + 1

    calls = sum(item["calls"] for item in grouped.values())
    success = sum(item["success"] for item in grouped.values())
    errors = sum(item["errors"] for item in grouped.values())
    throttled = sum(item["throttled"] for item in grouped.values())
    lines = [
        f"Total llm calls = {calls}",
        f"Total success = {success}",
        f"Total error llm calls errored out = {errors}",
        f"By model, {label}:",
    ]
    ordered = [name for name in KNOWN_CLIENTS if name in grouped]
    ordered.extend(sorted(name for name in grouped if name not in KNOWN_CLIENTS))
    for name in ordered:
        item = grouped[name]
        pieces = [
            f"calls {item['calls']}",
            f"success {item['success']}",
            f"errors {item['errors']}",
            f"throttled {item['throttled']}",
            f"token_used {item['tokens']}",
            f"total latency (in seconds) {_seconds(item['latency_ms'])}",
        ]
        http = _codes(item["http"], "HTTP")
        sse = _codes(item["sse"], "SSE")
        extra = ", ".join(part for part in (http, sse) if part)
        line = f"{name}: " + ", ".join(pieces)
        if extra:
            line += ", " + extra
        lines.append(line)

    rate = 0 if calls == 0 else round(100 * success / calls)
    slow = sum(1 for value in latencies if value >= SLOW_MS)
    tool_runs = sum(int(row["n"] or 0) for row in runs if row["kind"] == "tool")
    agent_runs = sum(int(row["n"] or 0) for row in runs if row["kind"] == "agent")
    busiest = ""
    for row in runs:
        if row["kind"] == "tool":
            busiest = f" Busiest tool: {row['name']}."
            break
    per_hour = 0 if window_hours <= 0 else calls / window_hours
    seen = []
    for name in ordered:
        models = grouped[name]["upstream"]
        if models:
            top = max(models, key=models.get)
            seen.append(f"{name} {top}")
    lines.extend(
        [
            "SRE report",
            f"Success rate: {rate}%",
            f"p95 latency: {_seconds(_p95(latencies))} seconds",
            f"Slow calls over 8 seconds: {slow}",
            f"Tool runs: {tool_runs}. Agent runs: {agent_runs}.{busiest}",
            f"Calls per hour: {per_hour:.1f}. {_health(calls, errors, throttled)}",
            "Models seen: " + (", ".join(seen) if seen else "none"),
            "You can also query stats 5, where 5 is the number of days (1 to 10).",
        ]
    )
    return "\n".join(lines)


def _ranked(rows, field: str, limit: int = 10) -> str:
    ordered = sorted(rows, key=lambda row: (-int(row[field] or 0), str(row["model"])))
    lines = []
    for row in ordered[:limit]:
        count = int(row[field] or 0)
        if count <= 0:
            continue
        lines.append(f"{row['model']} {count}")
    return ", ".join(lines) if lines else "none"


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
    """Keep 10 days of traces, then alert once per hour and on a bad model."""
    ensure()
    trimmed = retain()
    now = _now()
    hour = _hour(now)
    rows = _hour_groups(_stamp(now - timedelta(hours=1)))
    note = "Trimmed model traces older than 10 days." if trimmed else ""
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
    return note