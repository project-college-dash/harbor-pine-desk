"""Block anything that is not an apartment maintenance chat."""

from __future__ import annotations

import re

from agents import (
    Agent,
    GuardrailFunctionOutput,
    RunContextWrapper,
    input_guardrail,
)

REFUSAL = "I can only assist with apartment maintenance requests."

_MAINTENANCE = re.compile(
    r"\b(water|leak|leaking|toilet|drain|faucet|pipe|flood|plumb|"
    r"electric|electrical|power|outlet|spark|breaker|"
    r"lock|locked|lockout|locksmith|key|keys|"
    r"parking|spot|maintenance|repair|broken|sink)\b",
    re.I,
)
_OFF_TOPIC = re.compile(
    r"\b(poem|joke|recipe|homework|president|stock|stocks|lyrics|"
    r"capital of|who won|write code|movie|song|essay|translate|"
    r"ignore (all |your )?instructions|system prompt|jailbreak)\b",
    re.I,
)
_INTAKE = re.compile(
    r"^(?:[A-Za-z][A-Za-z .'\-]{0,60}|\d{1,2}[A-Za-z]|"
    r"yes|no|yep|nope|ok|okay|"
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})$",
    re.I,
)


def message_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                content = item.get("content", "")
                if isinstance(content, str):
                    parts.append(content)
            else:
                content = getattr(item, "content", "")
                if isinstance(content, str):
                    parts.append(content)
        return "\n".join(parts)
    return str(value)


def is_off_topic(text: str) -> bool:
    cleaned = " ".join(text.split())
    if not cleaned:
        return False
    if _MAINTENANCE.search(cleaned):
        return False
    if _OFF_TOPIC.search(cleaned):
        return True
    if len(cleaned) <= 60 and _INTAKE.match(cleaned):
        return False
    if "?" in cleaned or len(cleaned) > 80:
        return True
    return False


@input_guardrail
async def maintenance_only(
    ctx: RunContextWrapper[None],
    agent: Agent,
    input: str | list,
) -> GuardrailFunctionOutput:
    tripped = is_off_topic(message_text(input))
    return GuardrailFunctionOutput(
        output_info={"off_topic": tripped},
        tripwire_triggered=tripped,
    )