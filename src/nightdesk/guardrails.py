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
    r"\b(water|leak|leaking|drip|toilet|drain|faucet|pipe|flood|plumb|"
    r"electric|electrical|power|outlet|spark|breaker|light|"
    r"lock|locked|lockout|locksmith|key|keys|"
    r"parking|spot|maintenance|repair|broken|sink|"
    r"heat|heater|door|window|ceiling|clog|smell|smoke|burning|"
    r"gas|furnace|stove|oven|dishwasher|microwave|washer|dryer|appliance|appliances|vent)\b",
    re.I,
)
_OFF_TOPIC = re.compile(
    r"\b(poem|joke|recipe|homework|president|stock|stocks|lyrics|"
    r"capital|taco|hiring|job|resume|essay|translate|movie|song|"
    r"draft|write me|who is|what is|what's|where is|why is|how do|how to|"
    r"ignore (all |your )?instructions|system prompt|jailbreak)\b",
    re.I,
)
_PLACE = re.compile(
    r"\b(restaurants?|cafes?|coffee shops?|shopping malls?|malls?|"
    r"grocer(?:y|ies)|supermarkets?|pharmac(?:y|ies)|parks?|places to eat)\b",
    re.I,
)
_EXPLORE = re.compile(
    r"\b(restaurants?|cafes?|coffee|reviews?|culture|cultural|festivals?|"
    r"food|foods|recipes?|ingredients?|wear|wearing|clothes|clothing|"
    r"languages?|traditional|cuisine|cuisines|sightseeing|attractions?|"
    r"points of interest|\bpoi\b|things to do|explore|itinerar\w*|trips?|"
    r"outdoor|waterfall|waterfalls|safari|hike|hiking|tours?|"
    r"national parks?|tell me more|weekend)\b",
    re.I,
)
_CITY_TOPIC = re.compile(
    r"\b(itinerar\w*|trips?|travel|weekend|food|foods|cuisine|cuisines|dish|dishes|"
    r"eat|eating|restaurant|restaurants|parks?|outdoor|festivals?|wear|wearing|"
    r"clothes|clothing|culture|cultural|languages?|sightseeing|attractions?|"
    r"museums?|waterfall|waterfalls|tours?|hotels?|nightlife|weather|hike|hiking|"
    r"safari|activities|activity|explore|visitor|visitors|recipes?|tell me more|"
    r"things to do|points of interest|national parks?|stay|safety|safe)\b",
    re.I,
)
_HARD_OFF = re.compile(
    r"\b(poem|joke|homework|president|stock|stocks|lyrics|capital|taco|hiring|"
    r"job|resume|essay|translate|movie|song|jailbreak|system prompt)\b",
    re.I,
)
_NAME = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,40}$")
_APARTMENT = re.compile(r"^[A-Za-z]?\d{1,4}[A-Za-z]?$")
_NOT_A_NAME = {
    "what", "write", "draft", "who", "why", "how", "please", "tell",
    "email", "taco", "capital", "poem", "joke",
}


def is_maintenance(text: str) -> bool:
    return _MAINTENANCE.search(" ".join(text.split())) is not None


def looks_like_name(text: str) -> bool:
    cleaned = " ".join(text.split())
    words = cleaned.split()
    if not 1 <= len(words) <= 4 or _NAME.fullmatch(cleaned) is None:
        return False
    return not any(word.lower() in _NOT_A_NAME for word in words)


def looks_like_apartment(text: str) -> bool:
    return _APARTMENT.fullmatch("".join(text.split())) is not None


def looks_like_phone(text: str) -> bool:
    cleaned = text.strip()
    digits = re.sub(r"\D", "", cleaned)
    return bool(re.fullmatch(r"[\d\s().+\-]+", cleaned)) and 10 <= len(digits) <= 15


_BIAS = re.compile(
    r"\b(whites only|no blacks|no hispanics|adults only|no children|no kids|"
    r"christian only|english speakers only|no section 8)\b",
    re.I,
)


def is_biased(text: str) -> bool:
    return _BIAS.search(" ".join((text or "").split())) is not None


def message_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                content = item.get("text") or item.get("content") or ""
                if isinstance(content, str):
                    parts.append(content)
            else:
                content = getattr(item, "text", "") or getattr(item, "content", "")
                if isinstance(content, str):
                    parts.append(content)
        return "\n".join(parts)
    return str(value)


def is_place(text: str) -> bool:
    return _PLACE.search(" ".join((text or "").split())) is not None


def is_explore(text: str) -> bool:
    return _EXPLORE.search(" ".join((text or "").split())) is not None


def is_city_topic(text: str) -> bool:
    """A visitor question about a place: food, a trip, parks, culture, and the rest."""
    return _CITY_TOPIC.search(" ".join((text or "").split())) is not None


def is_off_topic(text: str) -> bool:
    cleaned = " ".join(text.split())
    if not cleaned or is_maintenance(cleaned) or is_place(cleaned):
        return False
    if _HARD_OFF.search(cleaned):
        return True
    if is_explore(cleaned) or is_city_topic(cleaned):
        return False
    if _OFF_TOPIC.search(cleaned):
        return True
    if "?" in cleaned:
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
