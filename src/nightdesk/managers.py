"""Who runs which tool.

The chat desk is a Python manager. It calls plan_tools and then the real
functions. The Agent objects exist for the OpenAI Agents SDK, and they call
the same functions. The chat does not call the model unless NIGHTDESK_CLERK=1.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from nightdesk.guardrails import is_maintenance, is_off_topic, is_place

INSTRUCTIONS = (
    "You are the Harbor and Pine manager. Do not answer from memory. "
    "Call one required tool, or every tool the goal needs. Do not skip a required tool. "
    "verify_resident is required before a ticket, a cart add, or a checkout. "
    "search_homes is required before you name a rent, a unit, or a building. "
    "read_maintenance_guide is required before open_ticket. "
    "checkout_lease is required before you say a lease is signed. "
    "cleanup_old_rows is required when the job is old data. "
    "nearby_places is required for restaurants, groceries, and malls. "
    "If the person asks for a poem, a job letter, or trivia, call no tools and refuse. "
    "Never invent a phone number, a rent, or a ticket number. "
    "Reply in under 90 words."
)


@dataclass
class ShopQuery:
    city: str
    state: str
    bedrooms: int
    max_rent: int
    must: str
    radius_miles: int


def plan_tools(goal: str) -> list[str]:
    text = " ".join((goal or "").lower().split())
    if not text or (is_off_topic(text) and not is_maintenance(text)):
        return []
    if is_place(text):
        return ["nearby_places"]
    if any(word in text for word in ("checkout", "sign the lease", "sign lease")):
        return ["verify_resident", "checkout_lease"]
    if any(word in text for word in ("cart", "interest")):
        return ["verify_resident", "save_cart"]
    if any(word in text for word in ("clean", "purge", "old chat")):
        return ["cleanup_old_rows"]
    if is_maintenance(text) or any(word in text for word in ("ticket", "maintenance", "repair")):
        return ["verify_resident", "read_maintenance_guide", "open_ticket"]
    if any(word in text for word in ("rent", "home", "apartment", "condo", "shop", "house", "lease")):
        return ["verify_resident", "search_homes", "area_brief"]
    return ["verify_resident"]


def model_name() -> str:
    """Empty string means do not call a model. That is the free path."""
    if os.getenv("NIGHTDESK_CLERK") != "1":
        return ""
    return (os.getenv("OPENAI_MODEL") or "gpt-5.4-nano").strip()


def build_sales_manager():
    from agents import Agent, function_tool

    from nightdesk.area import area_brief, locate, portals
    from nightdesk.records import line_for, search_homes

    @function_tool
    def search_homes_tool(city: str, state: str, bedrooms: int, max_rent: int, must: str, radius_miles: int) -> str:
        """Required. Search Harbor and Pine homes. Do not invent a rent or a unit code."""
        lat, lon, how = locate(city, state)
        rows, note = search_homes(
            origin_lat=lat,
            origin_lon=lon,
            beds=bedrooms,
            max_rent=max_rent,
            must=must,
            radius=radius_miles,
        )
        lines = [f"Pin: {how}", note] + [line_for(row, index) for index, row in enumerate(rows, 1)]
        return "\n".join(line for line in lines if line)[:4000]

    @function_tool
    def area_brief_tool(city: str, state: str) -> str:
        """Optional with search. Weather, history, schools, food searches, and three state visits."""
        lat, lon, _how = locate(city, state)
        text = area_brief(city, state, lat, lon, False)
        links = "\n".join(f"{title}: {url}" for title, url in portals(city, state))
        return (text + "\n" + links)[:4000]

    agent = Agent(
        name="Sales manager",
        model=os.getenv("OPENAI_MODEL", "gpt-5.4-nano"),
        instructions=INSTRUCTIONS + " For a home search, search_homes is required. You may also call area_brief.",
        tools=[search_homes_tool, area_brief_tool],
    )
    return agent


def build_ops_manager():
    from agents import Agent, function_tool

    from nightdesk.housekeeping import sweep

    @function_tool
    def cleanup_old_rows() -> str:
        """Required for the weekly cleanup. Fold chats older than 7 days and delete old cart rows."""
        stats = sweep()
        return (
            f"Removed {stats['cart']} old cart rows, folded {stats['summaries']} chats, "
            f"deleted {stats['logs']} old logs."
        )

    return Agent(
        name="Operations manager",
        model=os.getenv("OPENAI_MODEL", "gpt-5.4-nano"),
        instructions=INSTRUCTIONS + " cleanup_old_rows is required. Do not delete a lease.",
        tools=[cleanup_old_rows],
    )