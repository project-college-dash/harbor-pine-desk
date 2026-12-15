"""Admin table commands for the Harbor and Pine desk.

Type admin, then the password, before any of these commands run.
Show prints rows as a table. Delete, update, and create also change
every linked table, then print each changed table.
"""

from __future__ import annotations

import hmac
import random
import re
import sqlite3
from datetime import datetime, timezone

from nightdesk.db import connect, init_db
from nightdesk.trace import emit

PASSWORD = "0220"
MAX_TRIES = 3
PAGE = 8
CELL = 72

PAIR = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*)=(.*?)(?=\s+[A-Za-z_][A-Za-z0-9_]*=|$)",
    re.S,
)
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# alias, sqlite table, key columns, how the key in the command is read
SPECS = (
    ("tenants", "tenants", ("apartment",), "apt"),
    ("tenant", "tenants", ("apartment",), "apt"),
    ("guest_spots", "guest_spots", ("code",), "text"),
    ("guest_spot", "guest_spots", ("code",), "text"),
    ("tickets", "tickets", ("id",), "int"),
    ("ticket", "tickets", ("id",), "int"),
    ("apartments", "apartments", ("apartment",), "text"),
    ("apartment", "apartments", ("apartment",), "text"),
    ("leases", "leases", ("lease_id",), "text"),
    ("lease", "leases", ("lease_id",), "text"),
    ("cart", "cart", ("id",), "int"),
    ("chat_turns", "chat_turns", ("id",), "int"),
    ("chat_turn", "chat_turns", ("id",), "int"),
    ("chat_summaries", "chat_summaries", ("id",), "int"),
    ("chat_summary", "chat_summaries", ("id",), "int"),
    ("sources", "sources", ("url",), "text"),
    ("source", "sources", ("url",), "text"),
    ("preferences", "preferences", ("person_key",), "text"),
    ("preference", "preferences", ("person_key",), "text"),
    ("notifications", "notifications", ("id",), "int"),
    ("notification", "notifications", ("id",), "int"),
    ("outbox", "outbox", ("id",), "int"),
    ("model_usage", "model_usage", ("day",), "text"),
    ("email_usage", "email_usage", ("day",), "text"),
    ("llm_calls", "llm_calls", ("id",), "int"),
    ("llm_call", "llm_calls", ("id",), "int"),
    ("run_events", "run_events", ("id",), "int"),
    ("run_event", "run_events", ("id",), "int"),
    ("llm_names", "llm_names", ("id",), "int"),
    ("llm_name", "llm_names", ("id",), "int"),
    ("llm_alerts", "llm_alerts", ("model", "hour_key"), "pair"),
    ("llm_alert", "llm_alerts", ("model", "hour_key"), "pair"),
    ("llm_meta", "llm_meta", ("key",), "text"),
    ("housekeeping_log", "housekeeping_log", ("id",), "int"),
    ("housekeeping", "housekeeping_log", ("id",), "int"),
    ("suggestions", "suggestions", ("id",), "int"),
    ("suggestion", "suggestions", ("id",), "int"),
    ("city_sessions", "city_sessions", ("session_id",), "text"),
    ("city_session", "city_sessions", ("session_id",), "text"),
    ("city_search", "city_search", ("id",), "int"),
)

TABLES = {}
for alias, table, keys, kind in SPECS:
    TABLES[alias] = {"alias": alias, "table": table, "keys": keys, "kind": kind}

SHOW_NAMES = (
    "tenants",
    "guest_spots",
    "tickets",
    "apartments",
    "leases",
    "cart",
    "chat_turns",
    "chat_summaries",
    "sources",
    "preferences",
    "notifications",
    "outbox",
    "model_usage",
    "email_usage",
    "llm_calls",
    "run_events",
    "llm_names",
    "llm_alerts",
    "llm_meta",
    "housekeeping_log",
    "suggestions",
    "city_sessions",
    "city_search",
)

DELETE_LINES = (
    "delete tenant <apartment>",
    "delete guest_spot <code>",
    "delete ticket <id>",
    "delete apartment <apartment>",
    "delete lease <lease_id>",
    "delete cart <id>",
    "delete chat_turn <id>",
    "delete chat_summary <id>",
    "delete source <url>",
    "delete preference <person_key>",
    "delete notification <id>",
    "delete outbox <id>",
    "delete model_usage <day>",
    "delete email_usage <day>",
    "delete llm_call <id>",
    "delete run_event <id>",
    "delete llm_name <id>",
    "delete llm_alert <model> <hour>",
    "delete llm_meta <key>",
    "delete housekeeping <id>",
    "delete suggestion <id>",
    "delete city_session <session_id>",
    "delete city_search <id>",
)

PERSON_TABLES = ("chat_turns", "chat_summaries", "cart", "notifications", "preferences")


def _columns_table(headers: list[str], rows: list[list[str]]) -> str:
    """A markdown table Gradio already renders. No extra package."""
    head = "| " + " | ".join(headers) + " |"
    rule = "| " + " | ".join("---" for _ in headers) + " |"
    body = ["| " + " | ".join(cell if cell else " " for cell in row) + " |" for row in rows]
    return "\n".join([head, rule, *body])


def _chunk(items: list[str], size: int) -> list[list[str]]:
    rows = [items[index : index + size] for index in range(0, len(items), size)]
    if rows and len(rows[-1]) < size:
        rows[-1] = rows[-1] + [""] * (size - len(rows[-1]))
    return rows


def command_card() -> str:
    show = _columns_table(["Show", "Show", "Show"], _chunk([f"show {name}" for name in SHOW_NAMES], 3))
    delete = _columns_table(["Delete", "Delete"], _chunk(list(DELETE_LINES), 2))
    update = _columns_table(
        ["Update", "Example"],
        [
            ["update tenants <apartment> <column> <value>", "update tenants 114 phone 4255550100"],
            ["update tenants id:<id> <column> <value>", "update tenants id:12 email ada@example.com"],
            ["update <table> <key> <column> <value>", "update ticket 4 status closed"],
        ],
    )
    create = _columns_table(
        ["Create", "Example"],
        [
            ["create tenant full_name=... apartment=...", "create tenant full_name=Ada Lovelace apartment=114 phone=4255550100 email=ada@example.com"],
            ["create <table> column=value", "create suggestions body=Check old cart rows"],
        ],
    )
    return (
        "You are now acting as an admin user.\n\n"
        "Show\n\n"
        f"{show}\n\n"
        "Example: `show tenants`\n"
        "Example: `show tenants 2` for the next page.\n\n"
        "Delete\n\n"
        f"{delete}\n\n"
        "Example: `delete tenant 114`\n"
        "That removes the resident and every linked row for that apartment and that person. "
        "Tickets, email notes, leases, saved homes, chat rows, and preferences go with them. "
        "A guest spot is released, not removed. The apartment is marked available.\n\n"
        "Update\n\n"
        f"{update}\n\n"
        "Example: `update tenants 114 full_name Mina Brooks`\n"
        "A new name, apartment, email, or user id is copied into the linked tables. "
        "The reply lists every table that changed.\n\n"
        "Create\n\n"
        f"{create}\n\n"
        "Example: `create suggestions body=Check old cart rows`\n"
        "Creating a tenant also marks that apartment leased when the home is on file.\n\n"
        "Type admin to see this list again. Type exit to clear the chat. Type back for the previous prompt."
    )


def _password_ok(typed: str) -> bool:
    left = (typed or "").encode("utf-8")
    right = PASSWORD.encode("utf-8")
    if len(left) != len(right):
        hmac.compare_digest(right, right)
        return False
    return hmac.compare_digest(left, right)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _norm_apt(value: str) -> str:
    return "".join((value or "").upper().split())


def ensure_tables() -> None:
    """Create every table the admin commands can see. Safe to call more than once."""
    init_db()
    from nightdesk.emailer import ensure_outbox
    from nightdesk.llm_stats import ensure as ensure_stats
    from nightdesk.notify import ensure_notifications
    from nightdesk.records import ensure as ensure_records
    from nightdesk.tickets import ensure_guest_owner

    ensure_records()
    ensure_notifications()
    ensure_outbox()
    ensure_guest_owner()
    ensure_stats()
    from nightdesk.city_explore import ensure_tables as ensure_city_tables

    ensure_city_tables()
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS model_usage (
              day TEXT PRIMARY KEY,
              calls INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS email_usage (
              day TEXT PRIMARY KEY,
              sends INTEGER NOT NULL
            )
            """
        )


def _exists(conn: sqlite3.Connection, table: str) -> bool:
    if IDENT.fullmatch(table) is None:
        return False
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        ).fetchone()
        is not None
    )


def _columns(conn: sqlite3.Connection, table: str) -> list[dict]:
    if not _exists(conn, table):
        return []
    return [
        {"name": row[1], "type": row[2] or "", "notnull": int(row[3] or 0), "default": row[4], "pk": int(row[5] or 0)}
        for row in conn.execute(f"PRAGMA table_info({table})")
    ]


def _has(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(item["name"] == column for item in _columns(conn, table))


def _cell(value: object) -> str:
    if value is None:
        return ""
    text = " ".join(str(value).split()).replace("|", "∣")
    if len(text) > CELL:
        return text[: CELL - 3] + "..."
    return text


def _as_dicts(rows: list) -> list[dict]:
    return [{key: row[key] for key in row.keys()} for row in rows]


def _select(conn: sqlite3.Connection, sql: str, params: tuple | list = ()) -> list[dict]:
    return _as_dicts(conn.execute(sql, params).fetchall())


def _anchor(columns: list[str]) -> str:
    for name in ("id", "apartment", "code", "lease_id", "person_key", "url", "day", "key", "user_id"):
        if name in columns:
            return name
    return columns[0]


def _markdown_rows(rows: list[dict]) -> str:
    if not rows:
        return ""
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    if len(columns) <= 6:
        groups = [columns]
    else:
        anchor = _anchor(columns)
        rest = [name for name in columns if name != anchor]
        groups = [[anchor, *rest[index : index + 4]] for index in range(0, len(rest), 4)]
    blocks = []
    for index, group in enumerate(groups, 1):
        label = f"Columns {index} of {len(groups)}\n\n" if len(groups) > 1 else ""
        table = _columns_table(group, [[_cell(row.get(name)) for name in group] for row in rows])
        blocks.append(label + table)
    return "\n\n".join(blocks)


def _stash(bucket: dict[str, list[dict]], table: str, rows: list[dict]) -> None:
    if not rows:
        return
    bucket.setdefault(table, []).extend(rows)


def _report(title: str, removed: dict[str, list[dict]], updated: dict[str, list[dict]]) -> str:
    parts = [title]
    if not removed and not updated:
        parts.append("No row changed.")
        return "\n\n".join(parts)
    for table, rows in removed.items():
        parts.append(f"Deleted from {table} ({len(rows)})\n\n{_markdown_rows(rows)}")
    for table, rows in updated.items():
        parts.append(f"Updated {table} ({len(rows)})\n\n{_markdown_rows(rows)}")
    return "\n\n".join(parts)


def _spec(token: str) -> dict | None:
    return TABLES.get((token or "").lower())


def _fetch_all(table: str) -> list[dict]:
    with connect() as conn:
        if not _exists(conn, table):
            return []
        rows = conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
    return _as_dicts(rows)


def _show(spec: dict, page_text: str | None) -> str:
    emit("admin_show")
    rows = _fetch_all(spec["table"])
    if not rows:
        return f"{spec['table']} has no rows."
    page = 1
    if page_text:
        if not page_text.isdigit() or int(page_text) < 1:
            return "Use a page number of 1 or more. Example: show tenants 2"
        page = int(page_text)
    start = (page - 1) * PAGE
    chunk = rows[start : start + PAGE]
    if not chunk:
        last = max(1, (len(rows) + PAGE - 1) // PAGE)
        return f"{spec['table']} has {len(rows)} rows. The last page is {last}."
    footer = f"{spec['table']}: {len(rows)} rows. Showing {start + 1}-{start + len(chunk)}."
    if start + PAGE < len(rows):
        footer += f" Next page: show {spec['alias']} {page + 1}"
    return footer + "\n\n" + _markdown_rows(chunk)


def _where(spec: dict, raw_key: str) -> tuple[str, list] | str:
    text = raw_key.strip()
    if not text:
        return "That command needs a key."
    with connect() as conn:
        names = {item["name"] for item in _columns(conn, spec["table"])}
    if text.lower().startswith("id:") and "id" in names:
        token = text.split(":", 1)[1].strip()
        if not token.isdigit():
            return "An id key must be a number. Example: delete tenant id:12"
        return "id = ?", [int(token)]
    kind = spec["kind"]
    column = spec["keys"][0]
    if kind == "int":
        if not text.isdigit():
            return f"That key must be a number. Example: delete {spec['alias']} 12"
        return f"{column} = ?", [int(text)]
    if kind == "apt":
        return "upper(replace(apartment, ' ', '')) = ?", [_norm_apt(text)]
    if kind == "pair":
        parts = text.split()
        if len(parts) != 2:
            left, right = spec["keys"]
            return f"Use both keys. Example: delete {spec['alias']} {left} {right}"
        return f"{spec['keys'][0]} = ? AND {spec['keys'][1]} = ?", [parts[0], parts[1]]
    return f"{column} = ?", [text]


def _column_names(table: str) -> set[str]:
    with connect() as conn:
        return {item["name"] for item in _columns(conn, table)}


def _matching(spec: dict, raw_key: str) -> list[dict] | str:
    found = _where(spec, raw_key)
    if isinstance(found, str):
        return found
    clause, params = found
    with connect() as conn:
        if not _exists(conn, spec["table"]):
            return []
        rows = conn.execute(f"SELECT * FROM {spec['table']} WHERE {clause}", params).fetchall()
    return _as_dicts(rows)


def _person_key(row: dict) -> str:
    first = (row.get("first_name") or "").casefold()
    last = (row.get("last_name") or "").casefold()
    if first or last:
        return f"{first}|{last}"
    parts = str(row.get("full_name") or "").split(None, 1)
    first = parts[0].casefold() if parts else ""
    last = parts[1].casefold() if len(parts) > 1 else ""
    return f"{first}|{last}" if first else ""


def _delete_where(conn: sqlite3.Connection, table: str, clause: str, params: tuple | list) -> list[dict]:
    if not _exists(conn, table):
        return []
    rows = _select(conn, f"SELECT * FROM {table} WHERE {clause}", params)
    if rows:
        conn.execute(f"DELETE FROM {table} WHERE {clause}", params)
    return rows


def _tenants_for_unit(conn: sqlite3.Connection, apartment: str) -> list[dict]:
    code = _norm_apt(apartment)
    if not code or not _exists(conn, "tenants"):
        return []
    return _select(
        conn,
        "SELECT * FROM tenants WHERE upper(replace(apartment, ' ', '')) = ?",
        (code,),
    )


def _mark_apartment(conn: sqlite3.Connection, apartment: str, status: str) -> dict | None:
    code = _norm_apt(apartment)
    if not code or not _exists(conn, "apartments") or not _has(conn, "apartments", "status"):
        return None
    current = _select(
        conn,
        "SELECT * FROM apartments WHERE upper(replace(apartment, ' ', '')) = ?",
        (code,),
    )
    if not current:
        return None
    if (current[0].get("status") or "") == status:
        return None
    conn.execute(
        "UPDATE apartments SET status = ? WHERE upper(replace(apartment, ' ', '')) = ?",
        (status, code),
    )
    again = _select(
        conn,
        "SELECT * FROM apartments WHERE upper(replace(apartment, ' ', '')) = ?",
        (code,),
    )
    return again[0] if again else None


def _release_unit(
    conn: sqlite3.Connection,
    apartment: str,
    removed: dict[str, list[dict]],
    updated: dict[str, list[dict]],
) -> None:
    code = _norm_apt(apartment)
    if not code or _tenants_for_unit(conn, code):
        return
    if _has(conn, "leases", "unit_code"):
        _stash(removed, "leases", _delete_where(conn, "leases", "upper(replace(unit_code, ' ', '')) = ?", (code,)))
    if _has(conn, "cart", "unit_code"):
        _stash(removed, "cart", _delete_where(conn, "cart", "upper(replace(unit_code, ' ', '')) = ?", (code,)))
    changed = _mark_apartment(conn, code, "available")
    if changed:
        _stash(updated, "apartments", [changed])


def _purge_person(conn: sqlite3.Connection, row: dict, removed: dict[str, list[dict]]) -> None:
    key = _person_key(row)
    if not key or key == "|":
        return
    for table in PERSON_TABLES:
        if _has(conn, table, "person_key"):
            _stash(removed, table, _delete_where(conn, table, "person_key = ?", (key,)))
    full = " ".join(str(row.get("full_name") or "").split())
    if full and _has(conn, "notifications", "detail"):
        _stash(
            removed,
            "notifications",
            _delete_where(conn, "notifications", "lower(detail) LIKE ?", (f"%{full.casefold()}%",)),
        )


def _purge_tenant(conn: sqlite3.Connection, row: dict, removed: dict[str, list[dict]], updated: dict[str, list[dict]]) -> None:
    if not _exists(conn, "tenants"):
        return
    still = _select(conn, "SELECT * FROM tenants WHERE id = ?", (int(row["id"]),))
    if not still:
        return
    row = still[0]
    tenant_id = int(row["id"])
    ticket_ids: list[int] = []
    if _exists(conn, "tickets"):
        tickets = _select(conn, "SELECT * FROM tickets WHERE tenant_id = ?", (tenant_id,))
        ticket_ids = [int(item["id"]) for item in tickets if item.get("id") is not None]
        if ticket_ids and _exists(conn, "outbox"):
            marks = ", ".join("?" for _ in ticket_ids)
            _stash(removed, "outbox", _delete_where(conn, "outbox", f"ticket_id IN ({marks})", ticket_ids))
        _stash(removed, "tickets", _delete_where(conn, "tickets", "tenant_id = ?", (tenant_id,)))
    if _exists(conn, "leases") and _has(conn, "leases", "tenant_id"):
        _stash(removed, "leases", _delete_where(conn, "leases", "tenant_id = ?", (tenant_id,)))
    if _has(conn, "guest_spots", "tenant_id"):
        spots = _select(conn, "SELECT * FROM guest_spots WHERE tenant_id = ?", (tenant_id,))
        if spots:
            conn.execute(
                "UPDATE guest_spots SET available = 1, tenant_id = NULL WHERE tenant_id = ?",
                (tenant_id,),
            )
            codes = [str(item.get("code") or "") for item in spots]
            marks = ", ".join("?" for _ in codes)
            _stash(
                updated,
                "guest_spots",
                _select(conn, f"SELECT * FROM guest_spots WHERE code IN ({marks})", codes),
            )
    user_id = str(row.get("user_id") or "")
    if user_id and _has(conn, "leases", "user_id"):
        _stash(removed, "leases", _delete_where(conn, "leases", "user_id = ?", (user_id,)))
    _purge_person(conn, row, removed)
    _stash(removed, "tenants", _delete_where(conn, "tenants", "id = ?", (tenant_id,)))
    _release_unit(conn, str(row.get("apartment") or ""), removed, updated)


def _purge_ticket(conn: sqlite3.Connection, row: dict, removed: dict[str, list[dict]]) -> None:
    ticket_id = int(row["id"])
    if _exists(conn, "outbox"):
        _stash(removed, "outbox", _delete_where(conn, "outbox", "ticket_id = ?", (ticket_id,)))
    _stash(removed, "tickets", _delete_where(conn, "tickets", "id = ?", (ticket_id,)))


def _purge_apartment(conn: sqlite3.Connection, row: dict, removed: dict[str, list[dict]], updated: dict[str, list[dict]]) -> None:
    code = _norm_apt(str(row.get("apartment") or ""))
    for tenant in _tenants_for_unit(conn, code):
        _purge_tenant(conn, tenant, removed, updated)
    if code and _has(conn, "leases", "unit_code"):
        _stash(removed, "leases", _delete_where(conn, "leases", "upper(replace(unit_code, ' ', '')) = ?", (code,)))
    if code and _has(conn, "cart", "unit_code"):
        _stash(removed, "cart", _delete_where(conn, "cart", "upper(replace(unit_code, ' ', '')) = ?", (code,)))
    _stash(
        removed,
        "apartments",
        _delete_where(conn, "apartments", "upper(replace(apartment, ' ', '')) = ?", (code,)),
    )


def _purge_lease(conn: sqlite3.Connection, row: dict, removed: dict[str, list[dict]], updated: dict[str, list[dict]]) -> None:
    lease_id = str(row.get("lease_id") or "")
    unit = str(row.get("unit_code") or "")
    _stash(removed, "leases", _delete_where(conn, "leases", "lease_id = ?", (lease_id,)))
    if unit and not _tenants_for_unit(conn, unit):
        changed = _mark_apartment(conn, unit, "available")
        if changed:
            _stash(updated, "apartments", [changed])


def _plain_delete(conn: sqlite3.Connection, spec: dict, row: dict, removed: dict[str, list[dict]]) -> None:
    found = _where(spec, _key_text(spec, row))
    if isinstance(found, str):
        return
    clause, params = found
    _stash(removed, spec["table"], _delete_where(conn, spec["table"], clause, params))


def _key_text(spec: dict, row: dict) -> str:
    if spec["kind"] == "pair":
        return " ".join(str(row.get(name) or "") for name in spec["keys"])
    if spec["kind"] == "int":
        return str(row.get(spec["keys"][0]) or "")
    if "id" in row and spec["table"] == "tenants":
        return f"id:{row['id']}"
    return str(row.get(spec["keys"][0]) or "")


def _delete(spec: dict, raw_key: str) -> str:
    emit("admin_delete")
    found = _matching(spec, raw_key)
    if isinstance(found, str):
        return found
    if not found:
        return f"No {spec['table']} row matches {raw_key.strip()}."
    removed: dict[str, list[dict]] = {}
    updated: dict[str, list[dict]] = {}
    try:
        with connect() as conn:
            for row in found:
                if spec["table"] == "tenants":
                    _purge_tenant(conn, row, removed, updated)
                elif spec["table"] == "tickets":
                    _purge_ticket(conn, row, removed)
                elif spec["table"] == "apartments":
                    _purge_apartment(conn, row, removed, updated)
                elif spec["table"] == "leases":
                    _purge_lease(conn, row, removed, updated)
                else:
                    _plain_delete(conn, spec, row, removed)
    except sqlite3.Error:
        return "The database rejected that delete. Nothing was changed."
    title = f"Deleted {len(found)} {spec['table']} match" + ("es." if len(found) != 1 else ".")
    title += " Linked rows were removed in the same step."
    return _report(title, removed, updated)


def _coerce(typedef: str, value: str):
    kind = typedef.upper()
    if any(word in kind for word in ("INT", "BOOL")):
        if value.isdigit() or (value.startswith("-") and value[1:].isdigit()):
            return int(value)
        return value
    if any(word in kind for word in ("REAL", "FLOA", "DOUB")):
        try:
            return float(value)
        except ValueError:
            return value
    return value


def _move_key(conn: sqlite3.Connection, table: str, column: str, old: str, new: str) -> list[dict]:
    if not old or old == new or not _has(conn, table, column):
        return []
    rows = _select(conn, f"SELECT * FROM {table} WHERE {column} = ?", (old,))
    if not rows:
        return []
    conn.execute(f"UPDATE {table} SET {column} = ? WHERE {column} = ?", (new, old))
    return _select(conn, f"SELECT * FROM {table} WHERE {column} = ?", (new,))


def _sync_tenant_links(conn: sqlite3.Connection, before: dict, after: dict) -> dict[str, list[dict]]:
    updated: dict[str, list[dict]] = {"tenants": [after]}
    old_key = _person_key(before)
    new_key = _person_key(after)
    if old_key and new_key and old_key != new_key:
        for table in PERSON_TABLES:
            _stash(updated, table, _move_key(conn, table, "person_key", old_key, new_key))
    old_user = str(before.get("user_id") or "")
    new_user = str(after.get("user_id") or "")
    if old_user and new_user and old_user != new_user:
        for table in ("tickets", "leases"):
            _stash(updated, table, _move_key(conn, table, "user_id", old_user, new_user))
    old_mail = str(before.get("email") or "")
    new_mail = str(after.get("email") or "")
    if old_mail and new_mail and old_mail != new_mail and _exists(conn, "outbox"):
        ticket_ids = [
            int(item["id"])
            for item in _select(conn, "SELECT id FROM tickets WHERE tenant_id = ?", (int(after["id"]),))
        ]
        if ticket_ids:
            marks = ", ".join("?" for _ in ticket_ids)
            rows = _select(
                conn,
                f"SELECT * FROM outbox WHERE to_email = ? AND ticket_id IN ({marks})",
                [old_mail, *ticket_ids],
            )
            if rows:
                conn.execute(
                    f"UPDATE outbox SET to_email = ? WHERE to_email = ? AND ticket_id IN ({marks})",
                    [new_mail, old_mail, *ticket_ids],
                )
                _stash(
                    updated,
                    "outbox",
                    _select(
                        conn,
                        f"SELECT * FROM outbox WHERE to_email = ? AND ticket_id IN ({marks})",
                        [new_mail, *ticket_ids],
                    ),
                )
    old_apt = _norm_apt(str(before.get("apartment") or ""))
    new_apt = _norm_apt(str(after.get("apartment") or ""))
    if old_apt and new_apt and old_apt != new_apt:
        if _has(conn, "leases", "unit_code") and _has(conn, "leases", "tenant_id"):
            rows = _select(conn, "SELECT * FROM leases WHERE tenant_id = ?", (int(after["id"]),))
            if rows:
                conn.execute(
                    "UPDATE leases SET unit_code = ? WHERE tenant_id = ?",
                    (new_apt, int(after["id"])),
                )
                _stash(updated, "leases", _select(conn, "SELECT * FROM leases WHERE tenant_id = ?", (int(after["id"]),)))
        if old_key and _has(conn, "cart", "unit_code"):
            rows = _select(
                conn,
                "SELECT * FROM cart WHERE person_key = ? AND upper(replace(unit_code, ' ', '')) = ?",
                (new_key or old_key, old_apt),
            )
            if rows:
                conn.execute(
                    "UPDATE cart SET unit_code = ? WHERE person_key = ? AND upper(replace(unit_code, ' ', '')) = ?",
                    (new_apt, new_key or old_key, old_apt),
                )
                _stash(
                    updated,
                    "cart",
                    _select(conn, "SELECT * FROM cart WHERE person_key = ? AND unit_code = ?", (new_key or old_key, new_apt)),
                )
        if not _tenants_for_unit(conn, old_apt):
            changed = _mark_apartment(conn, old_apt, "available")
            if changed:
                _stash(updated, "apartments", [changed])
        leased = _mark_apartment(conn, new_apt, "leased")
        if leased:
            _stash(updated, "apartments", [leased])
    return updated


def _retitle_names(conn: sqlite3.Connection, tenant_id: int, column: str) -> None:
    row = conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
    if row is None:
        return
    if column == "full_name":
        parts = str(row["full_name"] or "").split(None, 1)
        first = parts[0] if parts else ""
        last = parts[1] if len(parts) > 1 else ""
        conn.execute(
            "UPDATE tenants SET first_name = ?, last_name = ? WHERE id = ?",
            (first, last, tenant_id),
        )
        return
    if column in {"first_name", "last_name"}:
        full = " ".join(part for part in (row["first_name"] or "", row["last_name"] or "") if part).strip()
        if full:
            conn.execute("UPDATE tenants SET full_name = ? WHERE id = ?", (full, tenant_id))


def _update(spec: dict, raw_key: str, column: str, value: str) -> str:
    emit("admin_update")
    column = column.strip()
    if IDENT.fullmatch(column) is None:
        return "That column name is not valid."
    found = _matching(spec, raw_key)
    if isinstance(found, str):
        return found
    if not found:
        return f"No {spec['table']} row matches {raw_key.strip()}."
    if len(found) > 1:
        return (
            f"More than one {spec['table']} row matches. Nothing was changed.\n\n"
            + _markdown_rows(found[:8])
            + "\n\nUse id:<id> so only one row changes."
        )
    before = found[0]
    try:
        with connect() as conn:
            info = _columns(conn, spec["table"])
            real = {item["name"].lower(): item for item in info}
            picked = real.get(column.lower())
            if picked is None:
                names = ", ".join(item["name"] for item in info)
                return f"{spec['table']} has no column {column}. Columns: {names}"
            if picked["pk"] and picked["name"] in spec["keys"]:
                return "I will not change the key column. Delete the row and create it again if the key must change."
            stored = _coerce(picked["type"], value.strip())
            clause = _where(spec, raw_key)
            if isinstance(clause, str):
                return clause
            where, params = clause
            conn.execute(
                f"UPDATE {spec['table']} SET {picked['name']} = ? WHERE {where}",
                [stored, *params],
            )
            if spec["table"] == "tenants" and picked["name"] in {"full_name", "first_name", "last_name"}:
                _retitle_names(conn, int(before["id"]), picked["name"])
            after_rows = _select(conn, f"SELECT * FROM {spec['table']} WHERE {where}", params)
            if not after_rows:
                return "The row was not there after the update. Nothing else was changed."
            after = after_rows[0]
            if spec["table"] == "tenants":
                updated = _sync_tenant_links(conn, before, after)
            else:
                updated = {spec["table"]: [after]}
                if spec["table"] == "leases" and picked["name"] == "unit_code":
                    old_unit = str(before.get("unit_code") or "")
                    new_unit = str(after.get("unit_code") or "")
                    if old_unit and not _tenants_for_unit(conn, old_unit):
                        changed = _mark_apartment(conn, old_unit, "available")
                        if changed:
                            _stash(updated, "apartments", [changed])
                    leased = _mark_apartment(conn, new_unit, "leased")
                    if leased:
                        _stash(updated, "apartments", [leased])
    except sqlite3.Error:
        return "The database rejected that update. Nothing was changed."
    return _report(f"Updated {spec['table']}. Linked tables were changed in the same step.", {}, updated)


def _public_id(conn: sqlite3.Connection, table: str, column: str) -> str:
    for _ in range(30):
        value = str(random.randint(100000, 999999))
        if conn.execute(f"SELECT 1 FROM {table} WHERE {column} = ?", (value,)).fetchone() is None:
            return value
    raise RuntimeError("could not allocate an id")


def _create(spec: dict, body: str) -> str:
    emit("admin_create")
    pairs = {match.group(1).lower(): match.group(2).strip() for match in PAIR.finditer(body or "")}
    if not pairs:
        return "Name each column. Example: " + f"create {spec['alias']} column=value"
    updated: dict[str, list[dict]] = {}
    try:
        with connect() as conn:
            info = _columns(conn, spec["table"])
            known = {item["name"].lower(): item for item in info}
            unknown = [name for name in pairs if name not in known]
            if unknown:
                return "Unknown column: " + ", ".join(unknown)
            values: dict[str, object] = {}
            for name, item in known.items():
                if name in pairs:
                    values[item["name"]] = _coerce(item["type"], pairs[name])
            if spec["table"] == "tenants":
                full = str(values.get("full_name") or "")
                parts = full.split(None, 1)
                values.setdefault("first_name", parts[0] if parts else "")
                values.setdefault("last_name", parts[1] if len(parts) > 1 else "")
                if "apartment" in values:
                    values["apartment"] = _norm_apt(str(values["apartment"]))
                if "user_id" not in values:
                    values["user_id"] = _public_id(conn, "tenants", "user_id")
            if "created_at" in known and "created_at" not in values:
                values["created_at"] = _now()
            if spec["table"] == "leases" and "lease_id" not in values:
                values["lease_id"] = _public_id(conn, "leases", "lease_id")
            missing = []
            for item in info:
                if item["name"] in values:
                    continue
                if item["pk"] and "INT" in item["type"].upper() and item["default"] is None:
                    continue
                if item["notnull"] and item["default"] is None and not item["pk"]:
                    missing.append(item["name"])
            if missing:
                return "Add these columns: " + ", ".join(f"{name}=value" for name in missing)
            columns = list(values)
            marks = ", ".join("?" for _ in columns)
            names = ", ".join(columns)
            cursor = conn.execute(
                f"INSERT INTO {spec['table']} ({names}) VALUES ({marks})",
                [values[name] for name in columns],
            )
            row = conn.execute(
                f"SELECT * FROM {spec['table']} WHERE rowid = ?",
                (cursor.lastrowid,),
            ).fetchone()
            if row is None:
                return "The row was added, but I could not read it back."
            created = {key: row[key] for key in row.keys()}
            updated[spec["table"]] = [created]
            if spec["table"] == "tenants":
                leased = _mark_apartment(conn, str(created.get("apartment") or ""), "leased")
                if leased:
                    updated["apartments"] = [leased]
            if spec["table"] == "leases" and created.get("unit_code"):
                leased = _mark_apartment(conn, str(created.get("unit_code") or ""), "leased")
                if leased:
                    updated["apartments"] = [leased]
    except sqlite3.IntegrityError:
        return "That row conflicts with one that is already stored. Nothing was added."
    except sqlite3.Error:
        return "The database rejected that row. Nothing was added."
    return _report(f"Created 1 {spec['table']} row. Linked tables were changed in the same step.", {}, updated)


def _known_command(raw: str) -> bool:
    show = re.fullmatch(r"show\s+([A-Za-z_]+)(?:\s+(\d+))?", raw, re.I)
    if show:
        return _spec(show.group(1)) is not None
    delete = re.fullmatch(r"delete\s+([A-Za-z_]+)\s+(.+)", raw, re.I)
    if delete:
        return _spec(delete.group(1)) is not None
    update = re.fullmatch(r"update\s+([A-Za-z_]+)\s+(\S+)\s+([A-Za-z_][A-Za-z0-9_]*)\s+(.+)", raw, re.I)
    if update:
        return _spec(update.group(1)) is not None
    create = re.fullmatch(r"create\s+([A-Za-z_]+)\s+(.+)", raw, re.I)
    if create:
        return _spec(create.group(1)) is not None
    return False


def _home_text() -> str:
    from nightdesk.flow import GREETING

    return GREETING


def _lock(state: dict) -> str:
    state["admin_locked"] = True
    state["admin_gate"] = "locked"
    state["reset_chat"] = True
    emit("admin_locked")
    return _home_text()


def _alert_admin(state: dict) -> None:
    """Tell the owner. Never raises, and never includes a password."""
    import os

    try:
        from nightdesk.notify import push
        from nightdesk.visits import latest

        row = latest(str(state.get("session_id") or ""))
        name = " ".join(part for part in (state.get("first"), state.get("last")) if part).strip()
        detail = (
            f"Admin signed in. User: {name or 'Not Available'}. "
            f"IP: {row.get('ip') or 'Not Available'}. "
            f"MAC: not available. "
            f"City: {row.get('city') or 'Not Available'}. "
            f"Browser: {row.get('browser') or 'Not Available'}."
        )
        push("admin", detail)
        if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
            return
        from nightdesk.emailer import send_manager

        send_manager("Harbor and Pine admin sign-in", detail)
    except Exception:
        return


def route(text: str, state: dict) -> str | None:
    """Return an admin reply, or None when this message is not an admin command."""
    raw = " ".join((text or "").split())
    if not raw:
        return None
    word = raw.lower()
    gate = state.get("admin_gate") or ""
    if gate == "password":
        state["_admin_secret"] = True
        state["hide_user_text"] = True
        emit("admin_password")
        if _password_ok(raw):
            state["admin_gate"] = "open"
            state["admin_fails"] = 0
            state["admin_locked"] = False
            _alert_admin(state)
            return command_card()
        state["admin_fails"] = int(state.get("admin_fails") or 0) + 1
        if int(state["admin_fails"]) >= MAX_TRIES:
            return _lock(state)
        left = MAX_TRIES - int(state["admin_fails"])
        return f"That password does not match. {left} tries left. Type the admin password, or type exit to stop."
    if word == "admin":
        emit("admin")
        if state.get("admin_locked") or gate == "locked":
            return _lock(state)
        if gate == "open":
            return command_card()
        state["admin_gate"] = "password"
        state["admin_fails"] = 0
        return "Type the admin password."
    first = word.split()[0]
    if first not in {"show", "delete", "update", "create"}:
        return None
    if not _known_command(raw):
        return None
    if gate == "locked" or state.get("admin_locked"):
        return _lock(state)
    if gate != "open":
        return "Type admin, then the password, before using table commands."
    try:
        ensure_tables()
        answer = _dispatch_command(raw)
    except sqlite3.Error:
        return "The database could not run that command. Nothing was changed."
    return answer or "Type admin to see the table commands."


def _dispatch_command(raw: str) -> str | None:
    show = re.fullmatch(r"show\s+([A-Za-z_]+)(?:\s+(\d+))?", raw, re.I)
    if show:
        spec = _spec(show.group(1))
        if spec is None:
            return None
        return _show(spec, show.group(2))
    delete = re.fullmatch(r"delete\s+([A-Za-z_]+)\s+(.+)", raw, re.I)
    if delete:
        spec = _spec(delete.group(1))
        if spec is None:
            return None
        return _delete(spec, delete.group(2))
    update = re.fullmatch(r"update\s+([A-Za-z_]+)\s+(\S+)\s+([A-Za-z_][A-Za-z0-9_]*)\s+(.+)", raw, re.I)
    if update:
        spec = _spec(update.group(1))
        if spec is None:
            return None
        return _update(spec, update.group(2), update.group(3), update.group(4))
    create = re.fullmatch(r"create\s+([A-Za-z_]+)\s+(.+)", raw, re.I)
    if create:
        spec = _spec(create.group(1))
        if spec is None:
            return None
        return _create(spec, create.group(2))
    return None


def main() -> None:
    import os
    import tempfile
    from pathlib import Path

    os.environ["NIGHTDESK_SKIP_LIVE"] = "1"
    os.environ["PUSHOVER_USER"] = ""
    os.environ["PUSHOVER_TOKEN"] = ""
    folder = Path(tempfile.mkdtemp())
    import nightdesk.db as db

    db.DB_PATH = folder / "admin.db"
    ensure_tables()
    from nightdesk.db import insert_tenant
    from nightdesk.flow import fresh_state, turn

    def check(label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            raise SystemExit(f"FAILED {label} {detail}")
        print(f"pass -> {label}")

    state = fresh_state()
    answer, state, _steps = turn("show tenants", state)
    check("hidden before password", "Type admin" in answer, answer[:180])
    answer, state, _steps = turn("admin", state)
    check("asks for password", "password" in answer.lower(), answer)
    answer, state, _steps = turn("0000", state)
    check("wrong password", "does not match" in answer.lower(), answer)
    answer, state, _steps = turn("0220", state)
    check("admin confirmed", "acting as an admin user" in answer.lower(), answer[:120])
    check("show table", "| Show |" in answer and "show tenants" in answer and "show llm_calls" in answer)
    check("delete table", "| Delete |" in answer and "delete tenant <apartment>" in answer)
    check("update table", "| Update |" in answer and "update tenants 114 phone 4255550100" in answer)
    check("create table", "| Create |" in answer and "create suggestions body=Check old cart rows" in answer)

    tenant_id = insert_tenant("Ada Lovelace", "100", "4255550100", "ada@example.com")
    with connect() as conn:
        conn.execute(
            "INSERT INTO tickets (tenant_id, kind, emergency, summary, created_at) VALUES (?, 'water', 0, 'leak', ?)",
            (tenant_id, _now()),
        )
        conn.execute(
            "INSERT INTO chat_turns (person_key, role, text, created_at) VALUES ('ada|lovelace', 'user', 'kitchen leak', ?)",
            (_now(),),
        )
        conn.execute(
            "INSERT INTO leases (lease_id, tenant_id, unit_code, status, created_at) VALUES ('L100', ?, '100', 'active', ?)",
            (tenant_id, _now()),
        )
    answer, state, _steps = turn("show tenants", state)
    check("show tenants table", "| full_name |" in answer and "Ada Lovelace" in answer and "100" in answer, answer[:500])
    answer, state, _steps = turn("delete tenant 100", state)
    check("delete says tenants", "Deleted from tenants" in answer and "Ada Lovelace" in answer, answer[:400])
    check("delete says tickets", "Deleted from tickets" in answer and "leak" in answer, answer[:800])
    check("delete says chat", "Deleted from chat_turns" in answer and "kitchen leak" in answer, answer[:1200])
    check("delete says leases", "Deleted from leases" in answer and "L100" in answer, answer[:1600])
    with connect() as conn:
        left_tenant = conn.execute("SELECT COUNT(*) AS n FROM tenants").fetchone()["n"]
        left_ticket = conn.execute("SELECT COUNT(*) AS n FROM tickets").fetchone()["n"]
        left_chat = conn.execute("SELECT COUNT(*) AS n FROM chat_turns").fetchone()["n"]
        left_lease = conn.execute("SELECT COUNT(*) AS n FROM leases").fetchone()["n"]
    check("rows are gone", left_tenant == left_ticket == left_chat == left_lease == 0, f"{left_tenant},{left_ticket},{left_chat},{left_lease}")

    answer, state, _steps = turn(
        "create tenant full_name=Mina Brooks apartment=100 phone=4255550199 email=mina@example.com",
        state,
    )
    check("tenant created table", "Created 1 tenants row" in answer and "Mina Brooks" in answer and "| full_name |" in answer, answer[:700])
    answer, state, _steps = turn("update tenants 100 phone 4255550111", state)
    check("tenant updated table", "Updated tenants" in answer and "4255550111" in answer and "| phone |" in answer, answer[:700])
    answer, state, _steps = turn("update tenants 100 full_name Robert'); DROP TABLE tenants;--", state)
    check("injection stored as text", "DROP TABLE" in answer, answer[:500])
    answer, state, _steps = turn("show tenants", state)
    check("table still exists", "4255550111" in answer and "DROP TABLE" in answer, answer[:700])
    answer, state, _steps = turn("create suggestions body=Check old cart rows", state)
    check("suggestion created", "Created 1 suggestions row" in answer and "Check old cart rows" in answer, answer[:400])
    answer, state, _steps = turn("show not_a_table", state)
    check("unknown table is not a table command", "first name" in answer.lower() or "only assist" in answer.lower(), answer[:240])
    from nightdesk.chat import _opening, _snap, cleared, step_back

    greeting = _opening()
    base = fresh_state()
    base["session_id"] = "abc123abc123abcd"
    trail = [_snap(greeting, base)]
    later = greeting + [
        {"role": "user", "content": "Ada"},
        {"role": "assistant", "content": "Thanks. What is your last name?"},
    ]
    moved = dict(base)
    moved["phase"] = "last_name"
    moved["first"] = "Ada"
    moved["undo_at"] = 1
    trail.append(_snap(later, moved))
    history, backed, _who, same_trail = step_back(later, moved, trail)
    check("back one prompt", "first name" in history[-1]["content"].lower(), history[-1]["content"][:160])
    check("back restores the earlier step", backed.get("phase") == "first_name" and backed.get("undo_at") == 0, str(backed.get("phase")))
    history, backed, _who, same_trail = step_back(history, backed, same_trail)
    check("back stops at the start", "no earlier prompt" in history[-1]["content"].lower(), history[-1]["content"])
    opened, blank, _who, _box, _trail, _html = cleared(moved)
    check("exit clears the session", blank.get("phase") == "first_name" and blank.get("admin_gate") == "" and blank.get("session_id") != moved["session_id"])
    check("exit shows the greeting", "first name" in opened[0]["content"].lower())
    locked_state = fresh_state()
    answer, locked_state, _steps = turn("admin", locked_state)
    for _try in range(MAX_TRIES):
        answer, locked_state, _steps = turn("9999", locked_state)
    check("three wrong passwords lock admin", bool(locked_state.get("admin_locked")) and bool(locked_state.get("reset_chat")))
    answer, locked_state, _steps = turn("admin", locked_state)
    check("locked admin stays on the welcome screen", "first name" in answer.lower() and "password" not in answer.lower(), answer[:180])
    held = dict(moved)
    held["admin_locked"] = True
    held["admin_gate"] = "locked"
    _opened, still, _who, _box, _trail, _html = cleared(held)
    check("start over keeps the admin lock", still.get("admin_locked") is True and still.get("admin_gate") == "locked")
    print("admin -> passed")


if __name__ == "__main__":
    main()
