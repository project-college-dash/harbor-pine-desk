"""Prove the desk remembers the resident across two turns.

From the project root:
    uv run python src/nightdesk/memory_check.py
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from agents import Agent, Runner, SQLiteSession

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")


def main() -> None:
    key = os.getenv("OPENAI_API_KEY") or ""
    if not key.startswith("sk-"):
        raise SystemExit("OPENAI_API_KEY is missing from .env. Do not paste the key into chat.")

    session_id = "lesson5-" + datetime.now().strftime("%H%M%S")
    session = SQLiteSession(session_id, str(ROOT / "data" / "sessions.db"))
    agent = Agent(
        name="Harbor and Pine desk",
        instructions=(
            "You are the Harbor and Pine front desk in Everett. "
            "Use the conversation history. Do not invent a name or an apartment. "
            "When asked what you were already told, answer in one sentence "
            "and include the resident's name and apartment."
        ),
    )

    first = Runner.run_sync(
        agent,
        "My name is Ruth Okonkwo and I live in 4B.",
        session=session,
    )
    print(f"turn 1 -> {first.final_output}")

    second = Runner.run_sync(
        agent,
        "What is my name and apartment? Use only what I already told you.",
        session=session,
    )
    answer = str(second.final_output)
    print(f"turn 2 -> {answer}")
    lowered = answer.lower()
    if "ruth" not in lowered or "4b" not in lowered:
        raise SystemExit("memory failed: turn 2 did not keep the name and apartment")
    print(f"memory -> remembered Ruth Okonkwo in 4B (session {session_id})")


if __name__ == "__main__":
    main()