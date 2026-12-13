"""Harbor and Pine manager. Specialists are tools.

The chat desk does not call this manager. It would open a second ticket.
The chat calls build_clerk only, and only to shorten one problem sentence.

From the project root:
    uv run python src/nightdesk/desk.py
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from agents import Agent, InputGuardrailTripwireTriggered, Runner, SQLiteSession, function_tool
from dotenv import load_dotenv

from nightdesk.db import connect, find_tenant, init_db, insert_tenant
from nightdesk.guardrails import REFUSAL, maintenance_only
from nightdesk.pdf_reader import lookup_vendor
from nightdesk.tickets import assign_parking, file_request

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

MODEL = os.getenv("OPENAI_MODEL", "gpt-5.4-nano")
DAILY_LIMIT = int(os.getenv("NIGHTDESK_DAILY_LIMIT", "40"))


@function_tool
def identify_tenant(name: str, apartment: str) -> str:
    """Verify a Harbor and Pine resident by name and apartment before any ticket."""
    hit = find_tenant(name, apartment)
    if hit.status == "matched":
        spot = hit.parking_spot or "none"
        return f"Verified {hit.full_name} in {hit.apartment}. Assigned parking: {spot}."
    if hit.status == "name_mismatch":
        return (
            f"Apartment {hit.apartment} is registered to {hit.full_name}. "
            "Do not register another person there."
        )
    return "No tenant found. Ask for full name, apartment, phone, and email, then call register_tenant."


@function_tool
def register_tenant(full_name: str, apartment: str, phone: str, email: str) -> str:
    """Register a new resident when identify_tenant says they are unknown."""
    try:
        tenant_id = insert_tenant(full_name, apartment, phone, email)
    except ValueError as exc:
        return str(exc)
    return f"Registered {full_name.strip()} in {apartment} as tenant {tenant_id}."


@function_tool
def file_maintenance(name: str, apartment: str, kind: str, summary: str) -> str:
    """Open a water, electrical, lockout, or parking ticket for an already verified resident."""
    return file_request(name, apartment, kind, summary)


@function_tool
def resolve_parking(name: str, apartment: str) -> str:
    """Use the resident's real parking record. Assign a guest spot only if they have none."""
    return assign_parking(name, apartment).message


@function_tool
def water_vendor() -> str:
    """Read the water vendor from the Harbor and Pine packet. Do not invent a phone number."""
    hit = lookup_vendor("water")
    if not hit.found:
        return "The water section is missing from the packet. Do not invent a phone number."
    return f"VENDOR: {hit.name} PHONE: {hit.phone} {hit.detail}"


@function_tool
def electrical_vendor() -> str:
    """Read the electrical vendor from the Harbor and Pine packet. Do not invent a phone number."""
    hit = lookup_vendor("electrical")
    if not hit.found:
        return "The electrical section is missing from the packet. Do not invent a phone number."
    return f"VENDOR: {hit.name} PHONE: {hit.phone} {hit.detail}"


@function_tool
def lockout_brief() -> str:
    """Explain the daytime office rule versus the after-hours locksmith rule."""
    return (
        "If it is 7:00 PM to 7:00 AM Pacific, this is an emergency locksmith dispatch. "
        "If it is below 40 F, the resident waits in the lobby. "
        "If it is 7:00 AM to 7:00 PM, send them to the leasing office and do not dispatch a locksmith. "
        "The manager must call file_maintenance for the actual decision."
    )


def build_clerk() -> Agent:
    return Agent(
        name="Harbor and Pine clerk",
        model=MODEL,
        instructions=(
            "Rewrite the resident's note as one plain sentence about an apartment problem. "
            "Do not invent a vendor, a price, a phone number, or a ticket number. "
            "Do not ask a question."
        ),
    )


def build_manager() -> Agent:
    water = Agent(
        name="Water specialist",
        model=MODEL,
        instructions=(
            "Call water_vendor. Repeat the vendor name and phone exactly. "
            "Tell the manager to file a water ticket. Do not invent a number."
        ),
        tools=[water_vendor],
    )
    electrical = Agent(
        name="Electrical specialist",
        model=MODEL,
        instructions=(
            "Call electrical_vendor. Repeat the vendor name and phone exactly. "
            "Tell the manager to file an electrical ticket. Do not invent a number."
        ),
        tools=[electrical_vendor],
    )
    lockout = Agent(
        name="Lockout specialist",
        model=MODEL,
        instructions=(
            "Call lockout_brief and repeat it. Do not invent a locksmith. "
            "Tell the manager to call file_maintenance with kind lockout."
        ),
        tools=[lockout_brief],
    )
    parking = Agent(
        name="Parking specialist",
        model=MODEL,
        instructions=(
            "Tell the manager to call resolve_parking with the verified name and apartment. "
            "Do not invent a spot number."
        ),
    )
    return Agent(
        name="Harbor and Pine manager",
        model=MODEL,
        instructions=(
            "The resident is already verified. Do not ask for a name, apartment, phone, or email. "
            "You are the Harbor and Pine desk in Everett. "
            "You only handle water, electrical, lockout, and parking. "
            "If the message has a name, apartment, and a problem, call identify_tenant "
            "and then the matching specialist in this same turn. "
            "After the water or electrical specialist replies, call file_maintenance "
            "with that resident's name, apartment, kind, and a one-sentence summary. "
            "For parking, call resolve_parking. For lockout, call file_maintenance with kind lockout. "
            "Tell the resident the tool result, including the ticket number and the vendor phone. "
            "Do not change phone numbers. If a tool says Refused, say that and stop."
        ),
        tools=[
            identify_tenant,
            register_tenant,
            file_maintenance,
            resolve_parking,
            water.as_tool(
                tool_name="water_specialist",
                tool_description="Look up the Harbor and Pine plumber for a water problem.",
            ),
            electrical.as_tool(
                tool_name="electrical_specialist",
                tool_description="Look up the Harbor and Pine electrician.",
            ),
            lockout.as_tool(
                tool_name="lockout_specialist",
                tool_description="Explain the lockout clock and who to call.",
            ),
            parking.as_tool(
                tool_name="parking_specialist",
                tool_description="Explain that parking must be resolved from the resident record.",
            ),
        ],
        input_guardrails=[maintenance_only],
    )


def _usage_ok() -> bool:
    init_db()
    today = datetime.now(timezone.utc).date().isoformat()
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS model_usage (
              day TEXT PRIMARY KEY,
              calls INTEGER NOT NULL
            )
            """
        )
        row = conn.execute(
            "SELECT calls FROM model_usage WHERE day = ?",
            (today,),
        ).fetchone()
    return True if row is None else int(row["calls"]) < DAILY_LIMIT


def _usage_bump() -> None:
    today = datetime.now(timezone.utc).date().isoformat()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO model_usage (day, calls) VALUES (?, 1)
            ON CONFLICT(day) DO UPDATE SET calls = calls + 1
            """,
            (today,),
        )


def ask(agent: Agent, session_id: str, text: str) -> str:
    if not _usage_ok():
        return "The public desk has reached today's request limit. Please try again tomorrow."
    session = SQLiteSession(session_id, str(ROOT / "data" / "sessions.db"))
    try:
        result = Runner.run_sync(agent, text, session=session, max_turns=8)
    except InputGuardrailTripwireTriggered:
        return REFUSAL
    _usage_bump()
    return str(result.final_output)


def main() -> None:
    key = os.getenv("OPENAI_API_KEY") or ""
    if not key.startswith("sk-"):
        raise SystemExit("OPENAI_API_KEY is missing from .env. Do not paste the key into chat.")
    agent = build_manager()
    stamp = datetime.now().strftime("%H%M%S")
    refusal = ask(agent, f"off-topic-{stamp}", "Write me a poem about the ocean.")
    print(f"off-topic -> {refusal}")
    if refusal != REFUSAL:
        raise SystemExit("The off-topic guardrail did not return the required sentence.")
    water = ask(
        agent,
        f"water-{stamp}",
        "I'm Ruth Okonkwo in apartment 4B. Water is pouring from under the kitchen sink.",
    )
    print(f"water -> {water}")
    lowered = water.lower()
    if "soundview" not in lowered or "ticket" not in lowered:
        raise SystemExit("The water turn did not include the packet vendor and a ticket.")
    print("desk -> passed")


if __name__ == "__main__":
    main()