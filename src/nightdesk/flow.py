"""Python manager for the Harbor and Pine chat.

One question at a time. A free model runs only for a finished home search
and for one resolution of each of the five maintenance issues.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from nightdesk.area import area_brief, locate, parse_place, portals
from nightdesk.db import connect, insert_tenant, lease_state, lookup_identity, tenant_profile, ticket_detail, tickets_for, update_contact
from nightdesk.emailer import send_saved, stage_email
from nightdesk.guardrails import REFUSAL, is_biased, is_explore, is_maintenance, is_off_topic, is_place, looks_like_phone
from nightdesk.guides import guide_section
from nightdesk.housekeeping import sweep
from nightdesk.live_tools import everett_temperature
from nightdesk.llm import ask, ask_pair, show_model_exchange, unwrap_model_text
from nightdesk.llm_stats import report as llm_report
from nightdesk.llm_stats import tick as llm_tick
from nightdesk.managers import ShopQuery, plan_tools
from nightdesk.names import accept_name
from nightdesk.notify import push
from nightdesk.opportunity import missed_homes
from nightdesk.places import nearby_text, serper_links
from nightdesk.records import (
    add_cart,
    add_turn,
    cart_rows,
    clear_unit_from_carts,
    drop_cart,
    home_by_code,
    line_for,
    mark_status,
    load_pref,
    save_pref,
    search_homes,
    write_lease,
)
from nightdesk.tickets import classify_lockout, create_ticket
from nightdesk.trace import bind, emit, unbind


def _watch(fn, label: str | None = None):
    name = label or getattr(fn, "__name__", "call")

    def wrapped(*args, **kwargs):
        emit(name)
        return fn(*args, **kwargs)

    wrapped._impl = fn
    return wrapped


sweep = _watch(sweep)
llm_tick = _watch(llm_tick, "tick")
llm_report = _watch(llm_report, "llm_report")
plan_tools = _watch(plan_tools)
accept_name = _watch(accept_name)
lease_state = _watch(lease_state)
lookup_identity = _watch(lookup_identity)
tenant_profile = _watch(tenant_profile)
ticket_detail = _watch(ticket_detail)
tickets_for = _watch(tickets_for)
update_contact = _watch(update_contact)
insert_tenant = _watch(insert_tenant)
guide_section = _watch(guide_section)
everett_temperature = _watch(everett_temperature)
classify_lockout = _watch(classify_lockout)
create_ticket = _watch(create_ticket)
stage_email = _watch(stage_email)
send_saved = _watch(send_saved)
parse_place = _watch(parse_place)
locate = _watch(locate)
area_brief = _watch(area_brief)
portals = _watch(portals)
nearby_text = _watch(nearby_text)
serper_links = _watch(serper_links)
add_turn = _watch(add_turn)
add_cart = _watch(add_cart)
cart_rows = _watch(cart_rows)
drop_cart = _watch(drop_cart)
home_by_code = _watch(home_by_code)
line_for = _watch(line_for)
mark_status = _watch(mark_status)
save_pref = _watch(save_pref)
search_homes = _watch(search_homes)
clear_unit_from_carts = _watch(clear_unit_from_carts)
write_lease = _watch(write_lease)
push = _watch(push)
missed_homes = _watch(missed_homes)
ask = _watch(ask)

PACIFIC = ZoneInfo("America/Los_Angeles")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
NAME_RE = re.compile(r"[A-Za-z][A-Za-z' -]{1,39}")
RESERVED = {
    "yes", "no", "shop", "register", "extend", "maintenance", "checkout", "cart",
    "stop", "water", "email", "phone", "what", "write", "draft", "who", "why", "how",
    "admin", "exit", "back", "show", "delete", "update", "create",
}

GREETING = (
    "Welcome to Harbor and Pine. I help current residents with maintenance and leases, "
    "and I help anyone find a home. What is your first name?"
)

FAQS = {
    "water": [
        "No hot water",
        "Water is leaking",
        "The drain is slow",
        "The toilet will not stop running",
        "Water pressure is low",
    ],
    "electrical": [
        "An outlet does not work",
        "The breaker trips",
        "The lights flicker",
        "An outlet is warm",
        "One room has no power",
    ],
    "gas": [
        "I smell gas",
        "The furnace will not heat",
        "The pilot light is out",
        "The oven will not light",
        "The carbon monoxide alarm went off",
    ],
    "lockout": [
        "I am locked out",
        "The key broke in the lock",
        "The lock will not turn",
        "I lost my keys",
        "The door will not latch",
    ],
    "appliances": [
        "The refrigerator is warm",
        "The dishwasher will not drain",
        "A stove burner is dead",
        "The washer is leaking",
        "The dryer will not heat",
    ],
}

KINDS = {
    "water": "water",
    "electrical": "electrical",
    "electric": "electrical",
    "gas": "gas",
    "lock": "lockout",
    "lockout": "lockout",
    "appliances": "appliances",
    "appliance": "appliances",
}

HELP_LINKS = {
    "water": "https://www.epa.gov/watersense",
    "electrical": "https://www.osha.gov/electrical",
    "gas": "https://www.redcross.org/get-help/how-to-prepare-for-emergencies/types-of-emergencies/gas-leak.html",
    "lockout": "https://www.consumer.ftc.gov/",
    "appliances": "https://www.energy.gov/energysaver/appliances-and-electronics",
}


def fresh_state() -> dict:
    return {
        "phase": "first_name",
        "first": "",
        "last": "",
        "tenant_id": None,
        "apartment": "",
        "city": "",
        "state": "",
        "beds": 1,
        "max_rent": 0,
        "must": "none",
        "radius": 25,
        "shortlist": [],
        "checkout_unit": "",
        "phone": "",
        "email": "",
        "pending_kind": "",
        "pending_ticket": None,
        "pending_summary": "",
        "pending_next": "",
        "admin_gate": "",
        "admin_fails": 0,
        "undo_at": 0,
    }


def _copy(state: dict | None) -> dict:
    base = fresh_state()
    if state:
        base.update(state)
    base["shortlist"] = list(base.get("shortlist") or [])
    return base


def _key(state: dict) -> str:
    if state.get("first") and state.get("last"):
        return f"{state['first'].casefold()}|{state['last'].casefold()}"
    return ""


def _prompt(state: dict) -> str:
    phase = state["phase"]
    prompts = {
        "first_name": "What is your first name?",
        "last_name": "What is your last name?",
        "resident": "Are you a current resident? Reply yes or no.",
        "apartment": "What is the 3-digit apartment number?",
        "renew": "Your lease is inside 60 days. Reply extend, shop, or maintenance.",
        "unknown_choice": "Reply register, or shop.",
        "reg_phone": "What phone number should I save? Use 10 digits.",
        "reg_email": "What email should I save?",
        "reg_end": "Reply 12 for a twelve-month lease, or a lease end date as YYYY-MM-DD.",
        "menu": _menu(),
        "problem": "Reply with a number from the list, or describe the problem in one sentence.",
        "email_ask": "Reply yes to email this ticket, or no.",
        "email_confirm": "Reply yes to send to the saved email, or type a different email.",
        "phone_new": "What is the new phone number?",
        "email_new": "What is the new email?",
        "shop_city": "What city and state? Example: Havre, MT.",
        "shop_beds": "How many bedrooms? Reply 0 for a studio, up to 5.",
        "shop_rent": "What is the most you want to pay each month?",
        "shop_must": "What is the must-have? Reply pets, parking, balcony, laundry, apartment, condo, house, or none.",
        "shop_radius": "How many miles around that city? 25 is the usual answer.",
        "results": "Reply save and a number, wider, narrower, sign, or home.",
        "checkout_phone": "What phone number should I put on the lease?",
        "checkout_email": "What email should I put on the lease?",
        "end_confirm": "Reply END to terminate the lease with a $0 fee, or menu to go back.",
        "after_end": "Reply shop to look at homes, or stop.",
    }
    return prompts.get(phase, _menu())


def _menu() -> str:
    return (
        "Reply water, electrical, gas, lock, appliances, tickets, phone, email, end lease, shop, or extend. "
        "You can also type home, save, sign, stats, wider, narrower, or drop."
    )


def _commands() -> str:
    return "Commands: home, save, sign, shop, stats, wider, narrower, drop, extend, phone."


def _clean_model_text(reply: str | None) -> str:
    text = " ".join((reply or "").split())
    if not text or text.lower() in {"noted", "none", "n/a"}:
        return ""
    if any(mark in text.lower() for mark in ("as an ai", "todo", "lorem", "i cannot", "i can't")):
        return ""
    return text[:500]


def _five_lines(reply: str | None) -> str:
    text = unwrap_model_text(reply or "")
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    numbered = [line for line in lines if line[:1].isdigit()]
    return "\n".join((numbered or lines)[:5])


def _model_line(state: dict) -> str:
    client = str(state.pop("llm_client", "") or "").strip()
    model = str(state.pop("llm_model", "") or "").strip()
    seconds = state.pop("llm_seconds", None)
    lines = []
    if client:
        lines.append(f"llm: {client}")
        label = _provider_label(client)
        if label:
            lines.append(f"provider: {label}")
    if model:
        lines.append(f"model: {model}")
    if isinstance(seconds, (int, float)):
        lines.append(f"seconds: {float(seconds):.2f}")
    if not lines:
        return ""
    return "\n" + "\n".join(lines)


def _provider_label(client: str) -> str:
    names = {
        "google_client": "Google",
        "nvidia_client": "NVIDIA",
        "openrouter_client": "OpenRouter",
        "openai_client": "OpenAI",
        "grok_client": "Grok",
        "anthropic_client": "Anthropic",
    }
    parts = []
    for token in client.split(" and "):
        token = token.strip()
        if token:
            parts.append(names.get(token, token))
    return ", ".join(parts)


def _finish(answer: str, state: dict, steps: list[str], user_text: str):
    key = _key(state)
    if key and not state.get("skip_log"):
        add_turn(key, "user", user_text)
        add_turn(key, "assistant", answer)
    if "Commands:" not in answer:
        answer = answer.rstrip() + "\n" + _commands()
    answer = answer.rstrip() + _model_line(state)
    return answer, state, steps


def _refuse(state: dict, steps: list[str], user_text: str):
    steps.append("Blocked an off-topic message.")
    return _finish(f"{REFUSAL} {_prompt(state)}", state, steps, user_text)


def _name_ok(text: str) -> bool:
    if not accept_name(text):
        return False
    words = [word.strip("-'") for word in text.lower().split()]
    return not any(word in RESERVED for word in words)


def _profile(tenant_id: int) -> str:
    row = tenant_profile(tenant_id) or {}
    return (
        f"{row.get('full_name')} · apartment {row.get('apartment')} · {row.get('phone')} · "
        f"{row.get('email')} · lease {row.get('lease_start')} to {row.get('lease_end')}."
    )


def _days(tenant_id: int) -> int | None:
    row = tenant_profile(tenant_id) or {}
    raw = (row.get("lease_end") or "")[:10]
    if not raw:
        return None
    return (date.fromisoformat(raw) - date.today()).days


def _active(state: dict) -> bool:
    if not state.get("tenant_id"):
        return False
    row = tenant_profile(int(state["tenant_id"]))
    return bool(row) and lease_state(row) == "active"


def turn(text: str, state: dict | None, history: list | None = None):
    del history
    state = _copy(state)
    token = bind(str(state.get("session_id") or ""))
    try:
        return _dispatch(text, state)
    finally:
        unbind(token)


def _dispatch(text: str, state: dict):
    user_text = " ".join((text or "").replace("?", " ").split())
    steps = ["Read the message."]
    emit("turn")
    stats = sweep()
    if stats["cart"] or stats["summaries"] or stats["logs"]:
        steps.append(
            f"Cleanup removed {stats['cart']} old cart rows and folded {stats['summaries']} old chats."
        )
    if not user_text:
        return _finish("Please type a reply. " + _prompt(state), state, steps, user_text)
    try:
        note = llm_tick()
    except Exception:
        note = ""
    if note:
        steps.append(note)
    if is_biased(user_text):
        steps.append("Blocked a biased request.")
        return _finish("I will not filter homes or residents that way. " + _prompt(state), state, steps, user_text)
    admin = _admin(user_text, state, steps)
    if admin is not None:
        return admin
    routed = _command(user_text, state, steps)
    if routed is not None:
        return routed
    handler = {
        "first_name": _first,
        "last_name": _last,
        "resident": _resident,
        "apartment": _apartment,
        "renew": _renew,
        "unknown_choice": _unknown,
        "reg_phone": _reg_phone,
        "reg_email": _reg_email,
        "reg_end": _reg_end,
        "menu": _menu_turn,
        "problem": _problem,
        "email_ask": _email_ask,
        "email_confirm": _email_confirm,
        "phone_new": _phone_new,
        "email_new": _email_new,
        "shop_city": _shop_city,
        "shop_beds": _shop_beds,
        "shop_rent": _shop_rent,
        "shop_must": _shop_must,
        "shop_radius": _shop_radius,
        "results": _results,
        "sign_pick": _sign_pick,
        "checkout_phone": _checkout_phone,
        "checkout_email": _checkout_email,
        "end_confirm": _end_confirm,
        "after_end": _after_end,
    }.get(state["phase"], _menu_turn)
    emit(handler.__name__)
    return handler(user_text, state, steps)


def _pretty_name(text: str) -> str:
    words = []
    for word in text.split():
        pieces = []
        for piece in word.split("-"):
            pieces.append(piece[:1].upper() + piece[1:].lower() if piece else "")
        words.append("-".join(pieces))
    return " ".join(words)


def _known_place(state: dict) -> tuple[str, str] | None:
    if state.get("city") and state.get("state"):
        return str(state["city"]), str(state["state"])
    key = _key(state)
    if not key:
        return None
    pref = load_pref(key)
    if pref and pref.get("city") and pref.get("state"):
        state["city"] = pref["city"]
        state["state"] = pref["state"]
        if pref.get("beds") and not state.get("beds"):
            state["beds"] = pref["beds"]
        if pref.get("max_rent") and not state.get("max_rent"):
            state["max_rent"] = pref["max_rent"]
        if pref.get("radius") and not state.get("radius"):
            state["radius"] = pref["radius"]
        return str(pref["city"]), str(pref["state"])
    return None


def _places(text: str, state: dict, steps: list[str]):
    remembered = _known_place(state)
    if remembered:
        city, region = remembered
    else:
        cleaned = re.sub(
            r"\b(restaurants?|cafes?|coffee|shops?|shopping|malls?|grocer(?:y|ies)|supermarkets?|"
            r"pharmac(?:y|ies)|parks?|places|to|eat|near|nearby|around|in|the|a|an|what|are|is|show|me|find)\b",
            " ",
            text,
            flags=re.I,
        )
        found = parse_place(cleaned) or parse_place(text)
        if found:
            city, region = found
        else:
            city, region = "Everett", "WA"
    lat, lon, how = locate(city, region)
    steps.append(f"Looked up nearby places. The pin is {how}.")
    body = nearby_text(text, city, region, lat, lon)
    if state.get("beds") and state.get("max_rent"):
        body += (
            f"\nSaved search: {state['beds']} bedrooms, up to ${state['max_rent']}, "
            f"within {state.get('radius') or 25} miles of {city}, {region}."
        )
    links = portals(city, region)
    body += "\nOther apartments in this saved area, on Zillow, Redfin, Apartments.com, and the other portals:"
    body += "\n" + "\n".join(f"{title}: {url}" for title, url in links)
    return _finish(body, state, steps, text)


def _remember_model(state: dict, steps: list[str], client: str, model: str, caller) -> None:
    import nightdesk.llm as llm_mod

    if client:
        state["llm_client"] = client
    if model:
        state["llm_model"] = model
    impl = getattr(caller, "_impl", caller)
    if impl is llm_mod.ask or impl is llm_mod.ask_pair:
        state["llm_seconds"] = llm_mod.last_seconds()
    if client or model:
        steps.append(f"Called {client} {model}".strip())


def _category_note(kind: str, state: dict, steps: list[str]) -> str:
    link = HELP_LINKS.get(kind, "")
    issues = FAQS.get(kind) or []
    numbered = "\n".join(f"{index}. {item}" for index, item in enumerate(issues, 1))
    found = serper_links(f"apartment {kind} safety official help")
    reply = ""
    packet = f"Category: {kind}\nIssues:\n{numbered}\nAllowed link:\n{link}"
    sent = (
        "Write exactly 5 lines. Line N is one safe resolution the resident can try for issue N. "
        "Do not invent a phone number, a price, or a link. Do not add a sixth line.\n"
        + packet
    )
    if os.getenv("NIGHTDESK_SKIP_LIVE") != "1":
        reply, client, model = ask_pair(
            "maintenance",
            "Follow the resident message exactly.",
            sent,
            merge_instructions=(
                "Merge the two drafts into exactly 5 lines. "
                "Line N is the safer resolution for issue N. "
                "Do not invent a phone number, a price, or a link. Do not add a sixth line."
            ),
            max_tokens=360,
        )
        _remember_model(state, steps, client, model, ask_pair)
    lines = []
    shown = unwrap_model_text(reply or "")
    if shown:
        lines.append("One resolution for each issue:")
        lines.append(show_model_exchange(sent, shown, "Maintenance resolutions"))
    if link:
        lines.append(f"Help page: {link}")
    lines.extend(url for url in found if url)
    return "\n".join(line for line in lines if line)


def _admin(text: str, state: dict, steps: list[str]):
    from nightdesk.admin import route

    answer = route(text, state)
    if answer is None:
        return None
    secret = bool(state.pop("_admin_secret", None))
    steps.append("Ran an admin command.")
    if secret:
        state["skip_log"] = True
    result = _finish(answer, state, steps, text)
    state["skip_log"] = False
    return result


def _maybe_explore(text: str, state: dict, steps: list[str]):
    """Answer a question about the one city locked to this chat.

    Apartment search is untouched. A short place answer such as "Havre, MT"
    is still the shop city, not a visitor question. With no session city,
    the old nearby-places lookup stays.
    """
    if is_maintenance(text):
        return None
    from nightdesk.city_explore import different_city, explore_reply, focus, wants_city_answer

    picked = focus(str(state.get("session_id") or ""))
    if not picked:
        city = str(state.get("explore_city") or "").strip()
        country = str(state.get("explore_country") or "").strip()
        if not city or not country:
            return None
        picked = (city, country)
    city, country = picked
    if not wants_city_answer(text, city, country):
        return None
    other = different_city(text, city, country)
    if other:
        steps.append("Blocked a different explore city.")
        return _finish(
            f"This chat can explore {city}, {country} only. I will not look up {other[0]}, {other[1]}.",
            state,
            steps,
            text,
        )
    state["explore_city"] = city
    state["explore_country"] = country
    steps.append(f"Answered about {city}, {country} only.")
    body, meta = explore_reply(text, str(state.get("session_id") or ""), city, country)
    if meta.get("client"):
        state["llm_client"] = meta["client"]
        state["llm_model"] = meta.get("model") or ""
    if meta.get("live"):
        state["llm_seconds"] = float(meta.get("seconds") or 0)
    return _finish(body, state, steps, text)


def _command(text: str, state: dict, steps: list[str]):
    word = text.lower()
    explored = _maybe_explore(text, state, steps)
    if explored is not None:
        return explored
    if is_place(text) and not is_maintenance(text):
        short_name = state["phase"] in {"first_name", "last_name"} and len(text.split()) < 3 and "?" not in text
        if not short_name:
            return _places(text, state, steps)
    stats_match = re.fullmatch(r"(?:stats|llm stats)(?:\s+(\d+))?", word)
    if stats_match is not None:
        steps.append("Read the model counters.")
        raw_days = stats_match.group(1)
        if raw_days is None:
            return _finish(llm_report(), state, steps, text)
        days = int(raw_days)
        if not 1 <= days <= 10:
            return _finish(
                "Use a day count from 1 to 10. Example: stats 5.\n"
                "You can also query stats 5, where 5 is the number of days (1 to 10).",
                state,
                steps,
                text,
            )
        return _finish(llm_report(days), state, steps, text)
    if word in {"help", "commands"}:
        return _finish(_commands() + " " + _prompt(state), state, steps, text)
    if word == "home":
        return _go_home(state, steps, text)
    if word == "shop":
        if not state.get("first") or not state.get("last"):
            return None
        state["phase"] = "shop_city"
        steps.append("Started a home search.")
        return _finish("What city and state? Example: Havre, MT.", state, steps, text)
    if word == "extend":
        if _active(state):
            return _extend(state, steps, text)
        return None
    if word == "phone" and _active(state):
        state["phase"] = "phone_new"
        return _finish("What is the new phone number?", state, steps, text)
    if word in {"wider", "narrower"}:
        if state.get("phase") == "results":
            return _results(text, state, steps)
        return _finish("Start a search first. Reply shop.", state, steps, text)
    if word in {"save", "cart", "list", "saved"} or re.fullmatch(r"(save|cart)\s+\S+", word):
        if not state.get("first"):
            return None
        return _results(text, state, steps)
    if word in {"sign", "checkout"} or re.fullmatch(r"(sign|checkout)\s+\S+", word):
        if not state.get("first"):
            return None
        return _begin_checkout(text, state, steps)
    if word == "drop" or re.fullmatch(r"drop\s+\d+", word):
        if not state.get("first"):
            return None
        return _results(text, state, steps)
    return None


def _go_home(state: dict, steps: list[str], text: str):
    if not _active(state):
        return _finish("I can open the residence desk after you are verified. " + _prompt(state), state, steps, text)
    key = _key(state)
    row = tenant_profile(int(state["tenant_id"])) or {}
    if key:
        with connect() as conn:
            conn.execute("DELETE FROM chat_turns WHERE person_key = ?", (key,))
            conn.execute("DELETE FROM chat_summaries WHERE person_key = ?", (key,))
    state["shortlist"] = []
    state["checkout_unit"] = ""
    state["pending_kind"] = ""
    state["pending_ticket"] = None
    state["pending_summary"] = ""
    state["pending_next"] = ""
    state["apartment"] = str(row.get("apartment") or state.get("apartment") or "")
    state["phone"] = str(row.get("phone") or "")
    state["email"] = str(row.get("email") or "")
    state["phase"] = "menu"
    state["trim_chat"] = True
    state["skip_log"] = True
    steps.append("Cleared the chat and kept the resident.")
    answer = _finish(
        f"You are back at your residence desk. {_profile(int(state['tenant_id']))} "
        "Reply water, electrical, gas, lock, appliances, or tickets.",
        state,
        steps,
        text,
    )
    state["skip_log"] = False
    return answer


def _first(text: str, state: dict, steps: list[str]):
    if not _name_ok(text):
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("That does not look like a real first name. Use a name, not a sentence. " + _prompt(state), state, steps, text)
    state["first"] = _pretty_name(text)
    state["phase"] = "last_name"
    steps.append("Saved the first name.")
    return _finish("Thanks. What is your last name?", state, steps, text)


def _last(text: str, state: dict, steps: list[str]):
    if not _name_ok(text):
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("That does not look like a real last name. Use a name, not a sentence. " + _prompt(state), state, steps, text)
    state["last"] = _pretty_name(text)
    state["phase"] = "resident"
    steps.append("Saved the last name.")
    return _finish(f"Thanks, {state['first']} {state['last']}. Are you a current resident? Reply yes or no.", state, steps, text)


def _resident(text: str, state: dict, steps: list[str]):
    word = text.lower()
    if word in {"no", "n", "shop"}:
        state["phase"] = "shop_city"
        steps.append("Manager selected " + ", ".join(plan_tools("shop for an apartment")) + ".")
        return _finish("I will help you look at homes. What city and state? Example: Havre, MT.", state, steps, text)
    if word in {"yes", "y"}:
        state["phase"] = "apartment"
        steps.append("Manager selected verify_resident.")
        return _finish("What is the 3-digit apartment number?", state, steps, text)
    if is_off_topic(text):
        return _refuse(state, steps, text)
    return _finish("Reply yes or no.", state, steps, text)


def _apartment(text: str, state: dict, steps: list[str]):
    if text.lower() == "shop":
        state["phase"] = "shop_city"
        return _finish("What city and state? Example: Havre, MT.", state, steps, text)
    apt = "".join(text.split())
    if re.fullmatch(r"\d{3}", apt) is None:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Use exactly 3 digits, for example 201.", state, steps, text)
    state["apartment"] = apt
    ident = lookup_identity(state["first"], state["last"], apt)
    steps.append("Checked the resident record.")
    if ident.status == "matched" and ident.tenant_id:
        state["tenant_id"] = ident.tenant_id
        return _enter_home(state, steps, text)
    if ident.status == "expired" and ident.tenant_id:
        state["tenant_id"] = ident.tenant_id
        state["phase"] = "shop_city"
        return _finish(
            "That lease has ended, so I cannot open a maintenance ticket. "
            "What city and state should I search?",
            state, steps, text,
        )
    if ident.status == "other_apartment":
        return _finish(
            f"You are already registered in apartment {ident.other_apartment}. "
            "Reply with that number, or shop.",
            state, steps, text,
        )
    if ident.status == "apartment_taken":
        return _finish("That apartment is registered to someone else. Try another number, or reply shop.", state, steps, text)
    state["phase"] = "unknown_choice"
    return _finish("I do not have you in that apartment. Reply register, or shop.", state, steps, text)


def _enter_home(state: dict, steps: list[str], text: str):
    days = _days(int(state["tenant_id"]))
    profile = _profile(int(state["tenant_id"]))
    if days is not None and days <= 60:
        state["phase"] = "renew"
        steps.append("Lease is inside 60 days.")
        return _finish(
            f"Verified. {profile} The lease ends in {days} days. Reply extend, shop, or maintenance.",
            state, steps, text,
        )
    state["phase"] = "menu"
    steps.append("Verified an active resident.")
    return _finish(f"Verified. {profile} {_menu()}", state, steps, text)


def _renew(text: str, state: dict, steps: list[str]):
    word = text.lower()
    if word == "extend":
        return _extend(state, steps, text)
    if word == "shop":
        state["phase"] = "shop_city"
        return _finish("What city and state should I search?", state, steps, text)
    if word == "maintenance":
        state["phase"] = "menu"
        return _finish(_menu(), state, steps, text)
    if is_off_topic(text):
        return _refuse(state, steps, text)
    return _finish("Reply extend, shop, or maintenance.", state, steps, text)


def _unknown(text: str, state: dict, steps: list[str]):
    word = text.lower()
    if word == "shop":
        state["phase"] = "shop_city"
        return _finish("What city and state? Example: Havre, MT.", state, steps, text)
    if word == "register":
        state["phase"] = "reg_phone"
        steps.append("Starting registration.")
        return _finish("What phone number should I save? Use 10 digits.", state, steps, text)
    if is_off_topic(text):
        return _refuse(state, steps, text)
    return _finish("Reply register, or shop.", state, steps, text)


def _reg_phone(text: str, state: dict, steps: list[str]):
    if not looks_like_phone(text):
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Use a 10-digit phone number.", state, steps, text)
    state["phone"] = text
    state["phase"] = "reg_email"
    steps.append("Saved the phone number.")
    return _finish("What email should I save?", state, steps, text)


def _reg_email(text: str, state: dict, steps: list[str]):
    if EMAIL_RE.fullmatch(text) is None:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("That is not an email address.", state, steps, text)
    state["email"] = text
    state["phase"] = "reg_end"
    steps.append("Saved the email.")
    return _finish("Reply 12 for a twelve-month lease, or a lease end date as YYYY-MM-DD.", state, steps, text)


def _reg_end(text: str, state: dict, steps: list[str]):
    custom_end = None
    if text.lower() not in {"12", "12 months", "twelve"}:
        try:
            custom_end = date.fromisoformat(text)
        except ValueError:
            if is_off_topic(text):
                return _refuse(state, steps, text)
            return _finish("Reply 12, or a date as YYYY-MM-DD.", state, steps, text)
        if custom_end <= date.today():
            return _finish("The end date has to be after today.", state, steps, text)
    try:
        tenant_id = insert_tenant(
            f"{state['first']} {state['last']}",
            state["apartment"],
            state["phone"],
            state["email"],
        )
    except ValueError as exc:
        state["phase"] = "unknown_choice"
        return _finish(str(exc) + " Reply shop.", state, steps, text)
    state["tenant_id"] = tenant_id
    if custom_end is not None:
        with connect() as conn:
            conn.execute("UPDATE tenants SET lease_end = ? WHERE id = ?", (custom_end.isoformat(), tenant_id))
    row = tenant_profile(tenant_id) or {}
    home = home_by_code(state["apartment"]) or {}
    write_lease(
        tenant_id=tenant_id,
        user_id=row.get("user_id"),
        unit_code=state["apartment"],
        building=str(home.get("building") or "Harbor and Pine"),
        city=str(home.get("city") or "Everett"),
        state=str(home.get("state") or "WA"),
        start_date=str(row.get("lease_start") or date.today().isoformat()),
        end_date=str(row.get("lease_end") or ""),
        monthly_rent=int(home.get("rent") or 0),
        status="active",
    )
    state["phase"] = "menu"
    steps.append("Created the resident and the lease.")
    return _finish(f"Registered. {_profile(tenant_id)} {_menu()}", state, steps, text)


def _extend(state: dict, steps: list[str], text: str):
    if not _active(state):
        return _finish("I can extend a lease only for an active resident.", state, steps, text)
    row = tenant_profile(int(state["tenant_id"])) or {}
    raw = (row.get("lease_end") or date.today().isoformat())[:10]
    end = date.fromisoformat(raw) + timedelta(days=365)
    with connect() as conn:
        conn.execute("UPDATE tenants SET lease_end = ? WHERE id = ?", (end.isoformat(), state["tenant_id"]))
    home = home_by_code(str(row.get("apartment") or "")) or {}
    lease_id = write_lease(
        tenant_id=int(state["tenant_id"]),
        user_id=row.get("user_id"),
        unit_code=str(row.get("apartment") or ""),
        building=str(home.get("building") or "Harbor and Pine"),
        city=str(home.get("city") or ""),
        state=str(home.get("state") or ""),
        start_date=date.today().isoformat(),
        end_date=end.isoformat(),
        monthly_rent=int(home.get("rent") or 0),
        status="extended",
    )
    state["phase"] = "menu"
    steps.append("Extended the lease.")
    return _finish(
        f"Extended the lease through {end.isoformat()}. Lease record {lease_id}. Extra fee $0. {_menu()}",
        state, steps, text,
    )


def _menu_turn(text: str, state: dict, steps: list[str]):
    if not _active(state):
        state["phase"] = "shop_city"
        return _finish("I need an active resident before maintenance. What city and state should I search?", state, steps, text)
    word = text.lower()
    if word in KINDS:
        kind = KINDS[word]
        state["pending_kind"] = kind
        state["phase"] = "problem"
        steps.append("Manager selected " + ", ".join(plan_tools(kind + " maintenance")) + ".")
        lines = [f"{index}. {item}" for index, item in enumerate(FAQS[kind], 1)]
        guide = guide_section(kind)
        extra = _category_note(kind, state, steps)
        body = "From the maintenance packet: " + guide + "\n" + "\n".join(lines)
        if extra:
            body += "\n" + extra
        return _finish(body + "\nReply with a number, or describe it.", state, steps, text)
    if word == "tickets":
        rows = tickets_for(int(state["tenant_id"]))
        if not rows:
            return _finish("You have no tickets. " + _menu(), state, steps, text)
        lines = [f"Ticket {row['id']} · {row.get('kind')} · {row.get('status')}" for row in rows[:10]]
        return _finish("\n".join(lines), state, steps, text)
    if word == "phone":
        state["phase"] = "phone_new"
        return _finish("What is the new phone number?", state, steps, text)
    if word == "email":
        state["phase"] = "email_new"
        return _finish("What is the new email?", state, steps, text)
    if word in {"end lease", "end", "terminate"}:
        state["phase"] = "end_confirm"
        return _finish("Reply END to terminate the lease with a $0 fee, or menu to go back.", state, steps, text)
    if word == "shop":
        state["phase"] = "shop_city"
        return _finish("What city and state should I search?", state, steps, text)
    if word == "extend":
        return _extend(state, steps, text)
    if is_off_topic(text):
        return _refuse(state, steps, text)
    return _finish(_menu(), state, steps, text)


def _problem(text: str, state: dict, steps: list[str]):
    kind = state.get("pending_kind") or ""
    if not kind:
        state["phase"] = "menu"
        return _finish(_menu(), state, steps, text)
    if re.fullmatch(r"[1-5]", text):
        summary = FAQS[kind][int(text) - 1]
    elif is_maintenance(text):
        summary = text[:220]
    elif is_off_topic(text):
        return _refuse(state, steps, text)
    else:
        return _finish("Tell me the apartment problem, or reply with a number from 1 to 5.", state, steps, text)
    steps.append("Read the maintenance packet.")
    emergency = False
    prefix = ""
    if kind == "gas" and (summary == FAQS["gas"][0] or re.search(r"\b(smell|odor|rotten)\b", text, re.I)):
        prefix = "Leave the building and call 911. Do not use switches. "
        emergency = True
    if kind == "lockout":
        local = datetime.now(PACIFIC)
        temp = None
        if os.getenv("NIGHTDESK_SKIP_LIVE") != "1":
            weather = everett_temperature()
            temp = weather.temp_f if weather.ok else None
        prefix = classify_lockout(local, temp) + " "
        emergency = local.hour >= 19 or local.hour < 7
    decision = create_ticket(int(state["tenant_id"]), kind, summary, emergency)
    if not decision.created:
        state["phase"] = "menu"
        return _finish(decision.message + " " + _menu(), state, steps, text)
    detail = ticket_detail(int(state["tenant_id"]), int(decision.ticket_id or 0)) or {}
    nxt = f"{detail.get('vendor_name') or ''} {detail.get('vendor_phone') or ''}".strip()
    state["pending_ticket"] = decision.ticket_id
    state["pending_summary"] = summary
    state["pending_next"] = nxt or "Harbor and Pine Leasing (425) 555-0100"
    state["phase"] = "email_ask"
    steps.append(f"Opened ticket {decision.ticket_id}.")
    return _finish(
        f"{prefix}Ticket number {decision.ticket_id}. {decision.message} "
        f"{state['pending_next']}. Reply yes to email this ticket, or no.",
        state, steps, text,
    )


def _mail_on() -> bool:
    if (os.getenv("BREVO_API_KEY") or "").strip() and (os.getenv("GMAIL_ADDRESS") or "").strip():
        return True
    return bool((os.getenv("GMAIL_ADDRESS") or "").strip() and (os.getenv("GMAIL_APP_PASSWORD") or "").strip())


def _email_ask(text: str, state: dict, steps: list[str]):
    word = text.lower()
    if word in {"no", "n"}:
        state["phase"] = "menu"
        return _finish("I did not send an email. " + _menu(), state, steps, text)
    if word not in {"yes", "y"}:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Reply yes to email this ticket, or no.", state, steps, text)
    row = tenant_profile(int(state["tenant_id"])) or {}
    saved = str(row.get("email") or "").strip()
    state["phase"] = "email_confirm"
    steps.append("Asked the resident to confirm the email.")
    if saved:
        return _finish(
            f"I have {saved} on file for ticket {state.get('pending_ticket')}. "
            "Reply yes to send it there, or type a different email.",
            state, steps, text,
        )
    return _finish("What email should I send this ticket to?", state, steps, text)


def _deliver_ticket(state: dict, address: str, steps: list[str], text: str):
    row = tenant_profile(int(state["tenant_id"])) or {}
    if address and address != (row.get("email") or ""):
        update_contact(int(state["tenant_id"]), email=address)
        row = tenant_profile(int(state["tenant_id"])) or row
    staged = stage_email(
        str(row.get("full_name") or ""),
        str(row.get("apartment") or ""),
        int(state.get("pending_ticket") or 0),
        address,
        None,
        state.get("pending_summary") or "Maintenance request",
        state.get("pending_next") or "Harbor and Pine Leasing",
        transcript=f"Resident: {state.get('pending_summary') or ''}",
    )
    state["phase"] = "menu"
    if not staged.ok:
        return _finish(staged.message + " " + _menu(), state, steps, text)
    if _mail_on() and staged.outbox_id:
        sent = send_saved(int(staged.outbox_id))
        steps.append("Sent the ticket email.")
        return _finish(sent + " " + _menu(), state, steps, text)
    steps.append("Staged the ticket email.")
    return _finish(staged.message + " " + _menu(), state, steps, text)


def _email_confirm(text: str, state: dict, steps: list[str]):
    row = tenant_profile(int(state["tenant_id"])) or {}
    saved = str(row.get("email") or "").strip()
    if text.lower() in {"yes", "y"} and saved:
        return _deliver_ticket(state, saved, steps, text)
    if EMAIL_RE.fullmatch(text):
        return _deliver_ticket(state, text, steps, text)
    if is_off_topic(text):
        return _refuse(state, steps, text)
    if saved:
        return _finish(
            f"Reply yes to send ticket {state.get('pending_ticket')} to {saved}, or type a different email.",
            state, steps, text,
        )
    return _finish("Type the email address for this ticket.", state, steps, text)


def _phone_new(text: str, state: dict, steps: list[str]):
    if not looks_like_phone(text):
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Use a 10-digit phone number.", state, steps, text)
    update_contact(int(state["tenant_id"]), phone=text)
    state["phone"] = text
    state["phase"] = "menu"
    steps.append("Updated the phone number.")
    return _finish(f"Saved. {_profile(int(state['tenant_id']))} {_menu()}", state, steps, text)


def _email_new(text: str, state: dict, steps: list[str]):
    if EMAIL_RE.fullmatch(text) is None:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("That is not an email address.", state, steps, text)
    update_contact(int(state["tenant_id"]), email=text)
    state["email"] = text
    state["phase"] = "menu"
    steps.append("Updated the email.")
    return _finish(f"Saved. {_profile(int(state['tenant_id']))} {_menu()}", state, steps, text)


def _shop_city(text: str, state: dict, steps: list[str]):
    place = parse_place(text)
    if place is None:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Use a city and a state. Example: Havre, MT.", state, steps, text)
    state["city"], state["state"] = place
    state["phase"] = "shop_beds"
    steps.append(f"Saved the city {place[0]}, {place[1]}.")
    return _finish("How many bedrooms? Reply 0 for a studio, up to 5.", state, steps, text)


def _shop_beds(text: str, state: dict, steps: list[str]):
    if "studio" in text.lower():
        beds = 0
    else:
        match = re.search(r"\d+", text)
        if match is None or not 0 <= int(match.group()) <= 5:
            if is_off_topic(text):
                return _refuse(state, steps, text)
            return _finish("Reply with a number from 0 to 5.", state, steps, text)
        beds = int(match.group())
    state["beds"] = beds
    state["phase"] = "shop_rent"
    steps.append("Saved the bedroom count.")
    return _finish("What is the most you want to pay each month?", state, steps, text)


def _shop_rent(text: str, state: dict, steps: list[str]):
    digits = re.sub(r"[^\d]", "", text)
    if not digits:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Reply with a dollar amount, for example 1500.", state, steps, text)
    rent = int(digits)
    if not 200 <= rent <= 20000:
        return _finish("Use a monthly rent between 200 and 20000.", state, steps, text)
    state["max_rent"] = rent
    state["phase"] = "shop_must"
    steps.append("Saved the rent limit.")
    return _finish(
        "What is the must-have? Reply pets, parking, balcony, laundry, apartment, condo, house, or none.",
        state, steps, text,
    )


def _must(text: str) -> str | None:
    lowered = text.lower()
    for word, value in (
        ("parking", "parking"),
        ("balcony", "balcony"),
        ("laundry", "laundry"),
        ("terrace", "terrace"),
        ("pets", "pets"),
        ("pet", "pets"),
        ("condo", "condo"),
        ("house", "house"),
        ("apartment", "apartment"),
        ("none", "none"),
        ("any", "none"),
    ):
        if word in lowered:
            return value
    return None


def _shop_must(text: str, state: dict, steps: list[str]):
    must = _must(text)
    if must is None:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Reply pets, parking, balcony, laundry, apartment, condo, house, or none.", state, steps, text)
    state["must"] = must
    state["phase"] = "shop_radius"
    steps.append("Saved the preference.")
    return _finish("How many miles around that city? 25 is the usual answer.", state, steps, text)


def _shop_radius(text: str, state: dict, steps: list[str]):
    match = re.search(r"\d+", text)
    if match is None or not 1 <= int(match.group()) <= 3000:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Reply with a radius from 1 to 3000 miles.", state, steps, text)
    state["radius"] = int(match.group())
    return _run_search(state, steps, text)


def _shop_sentence(state: dict, steps: list[str], query: ShopQuery, rows: list[dict]) -> str:
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return ""
    from nightdesk.shop_search import listing_table, prepare_shop, shop_system

    del rows
    listings = []
    try:
        system, task, listings = prepare_shop(query)
    except Exception:
        print("shop research -> failed")
        from nightdesk.shop_search import fallback_openings

        listings = fallback_openings(query)
        system = (
            shop_system()
            + " Do not refuse. Do not say that no apartments exist. "
            "Use null for any field you cannot verify."
        )
        task = (
            f"Find currently advertised long-term rentals in {query.city}, {query.state}. "
            f"Bedrooms: {int(query.bedrooms)}. Maximum monthly rent: {int(query.max_rent)}. "
            f"Must-have: {query.must or 'none'}. Radius: {int(query.radius_miles)} miles. "
            "Listing pages were not retrieved for this run. Do not invent properties, prices, "
            "addresses, or URLs. Name the requirements to keep and the portals to check next. "
            "Do not say that no apartments exist."
        )
    reply = ""
    client = ""
    model = ""
    try:
        reply, client, model = ask("shop", system, task, max_tokens=2200)
    except Exception:
        print("shop model -> failed")
        reply, client, model = "", "", ""
    _remember_model(state, steps, client, model, ask)
    sentence = unwrap_model_text(reply or "")
    if not sentence.strip():
        sentence = (
            f"The apartment search for {query.city}, {query.state} finished without model text. "
            f"The request stayed at {int(query.bedrooms)} bedrooms, ${int(query.max_rent)} a month, "
            f"must-have {query.must or 'none'}, within {int(query.radius_miles)} miles. "
            "No listing was invented. Use the portal links in this reply and send the radius again to retry."
        )
    shown_task = str(task or "")[:14000]
    shown_reply = sentence if len(sentence) <= 12000 else sentence[:12000].rstrip() + "\n[truncated]"
    try:
        exchange = show_model_exchange(shown_task, shown_reply, "Apartment search")
    except Exception:
        exchange = (
            "Rewritten question\n"
            + shown_task
            + "\nLLM Original response\n"
            + shown_reply
        )
    parts = [exchange]
    if len(listings) < 20:
        try:
            from nightdesk.shop_search import fallback_openings

            seen = {str(hit.url).split("?")[0].rstrip("/").casefold() for hit in listings}
            for hit in fallback_openings(query):
                key = str(hit.url).split("?")[0].rstrip("/").casefold()
                if key in seen:
                    continue
                seen.add(key)
                listings.append(hit)
                if len(listings) >= 20:
                    break
        except Exception:
            listings = list(listings)
    try:
        table = listing_table(listings)
    except Exception:
        table = ""
    if table:
        parts.append(table)
    return "\n".join(part for part in parts if part)


def _run_search(state: dict, steps: list[str], text: str):
    emit("_run_search")
    query = ShopQuery(
        city=state["city"],
        state=state["state"],
        bedrooms=int(state["beds"]),
        max_rent=int(state["max_rent"]),
        must=state["must"],
        radius_miles=int(state["radius"]),
    )
    steps.append("Manager selected " + ", ".join(plan_tools("shop for an apartment")) + ".")
    lat, lon, how = locate(query.city, query.state)
    rows, note = search_homes(
        origin_lat=lat,
        origin_lon=lon,
        beds=query.bedrooms,
        max_rent=query.max_rent,
        must=query.must,
        radius=query.radius_miles,
    )
    state["shortlist"] = [row["code"] for row in rows]
    state["phase"] = "results"
    save_pref(_key(state), query.city, query.state, query.bedrooms, query.max_rent, query.must, query.radius_miles)
    steps.append(f"Ranked {len(rows)} homes inside {query.radius_miles} miles.")
    sentence = _shop_sentence(state, steps, query, rows)
    if not rows:
        message = (
            f"Market search for rentals inside {query.radius_miles} miles of {query.city}, {query.state}. "
            f"The distance pin is {how}."
        )
        lines = [message, "The same market is also listed on these portals:"]
        lines.extend(f"{title}: {url}" for title, url in portals(query.city, query.state))
        if sentence:
            lines.append(sentence)
        return _finish("\n".join(lines), state, steps, text)
    rural = any(row["rural"] for row in rows[:3])
    lines = [
        f"I found {len(rows)} Harbor and Pine homes inside {query.radius_miles} miles of {query.city}, {query.state}.",
        f"The distance pin is {how}.",
    ]
    if note:
        lines.append(note)
    lines.extend(line_for(row, index) for index, row in enumerate(rows, 1))
    lines.append("Reply save and a number, for example save 1. Reply wider or narrower. Reply sign after you save one. Reply home.")
    lines.append(area_brief(query.city, query.state, lat, lon, rural))
    lines.append("The same market is also listed on these portals:")
    lines.extend(f"{title}: {url}" for title, url in portals(query.city, query.state))
    if sentence:
        lines.append(sentence)
    return _finish("\n".join(lines), state, steps, text)


def _results(text: str, state: dict, steps: list[str]):
    lowered = text.lower()
    if lowered == "wider":
        state["radius"] = min(3000, int(state["radius"]) + 25)
        steps.append("Widened the radius.")
        return _run_search(state, steps, text)
    if lowered == "narrower":
        state["radius"] = max(5, int(state["radius"]) - 10)
        steps.append("Narrowed the radius.")
        return _run_search(state, steps, text)
    if lowered == "shop":
        state["phase"] = "shop_city"
        return _finish("What city and state?", state, steps, text)
    if lowered in {"maintenance", "menu"} and _active(state):
        state["phase"] = "menu"
        return _finish(_menu(), state, steps, text)
    if lowered in {"save", "cart", "list", "saved"}:
        rows = cart_rows(_key(state))
        if not rows:
            return _finish("Your list is empty. Reply save and a number from the search.", state, steps, text)
        lines = [
            f"{index}. {row['unit_code']} · {row.get('building') or 'Home'} · "
            f"{row.get('city') or ''}, {row.get('state') or ''} · ${row.get('rent') or ''}"
            for index, row in enumerate(rows, 1)
        ]
        return _finish("Saved homes:\n" + "\n".join(lines), state, steps, text)
    match = re.fullmatch(r"(?:save|cart)\s+(\d+|[A-Za-z]{2,4}-\d+|\d{3})", text, re.I)
    if match:
        token = match.group(1)
        if token.isdigit() and len(token) < 3:
            index = int(token) - 1
            if not 0 <= index < len(state["shortlist"]):
                return _finish("That number is not on the list.", state, steps, text)
            code = state["shortlist"][index]
        else:
            code = token.upper()
        steps.append("Manager selected " + ", ".join(plan_tools("save cart interest")) + ".")
        return _finish(add_cart(_key(state), code), state, steps, text)
    drop = re.fullmatch(r"drop\s+(\d+)", text, re.I)
    if drop:
        rows = cart_rows(_key(state))
        index = int(drop.group(1)) - 1
        if not 0 <= index < len(rows):
            return _finish("That number is not on your list.", state, steps, text)
        return _finish(drop_cart(_key(state), rows[index]["unit_code"]), state, steps, text)
    if lowered in {"checkout", "sign"} or re.fullmatch(r"(?:checkout|sign)\s+\S+", lowered):
        return _begin_checkout(text, state, steps)
    if is_off_topic(text):
        return _refuse(state, steps, text)
    return _finish("Reply save and a number, wider, narrower, sign, or home.", state, steps, text)


def _saved_list(rows: list[dict]) -> str:
    lines = ["Saved apartments:"]
    lines.extend(f"{index}. {row['unit_code']}" for index, row in enumerate(rows, 1))
    return "\n".join(lines)


def _pick_saved(rows: list[dict], token: str) -> str | None:
    token = token.strip()
    if token.isdigit():
        index = int(token) - 1
        if 0 <= index < len(rows):
            return str(rows[index]["unit_code"])
        return None
    code = token.upper()
    for row in rows:
        if str(row["unit_code"]).upper() == code:
            return str(row["unit_code"])
    return None


def _empty_sign(state: dict, steps: list[str], text: str):
    state["phase"] = "results" if state.get("city") else "shop_city"
    if state.get("city"):
        nxt = "Reply save and a number from the search, for example save 1."
    else:
        nxt = "Reply shop, choose a home, then reply save and a number."
    return _finish(
        "You need to save an apartment before you can sign. "
        "Shop first, then save a home you want to rent. "
        f"Nothing is signed yet. {nxt}",
        state,
        steps,
        text,
    )


def _begin_checkout(text: str, state: dict, steps: list[str]):
    rows = cart_rows(_key(state))
    if not rows:
        return _empty_sign(state, steps, text)
    match = re.fullmatch(r"(?:checkout|sign)\s+(\S+)", text.lower())
    if match:
        unit = _pick_saved(rows, match.group(1))
        if unit is None:
            state["phase"] = "sign_pick"
            return _finish(
                "That apartment is not on your saved list.\n"
                + _saved_list(rows)
                + "\nReply with one apartment number from this list.",
                state,
                steps,
                text,
            )
    elif len(rows) > 1:
        state["phase"] = "sign_pick"
        return _finish(
            "These apartments are saved. Enter one apartment number to sign. "
            "Example: sign 1, or the apartment code.\n" + _saved_list(rows),
            state,
            steps,
            text,
        )
    else:
        unit = str(rows[0]["unit_code"])
    return _move_to_sign(unit, state, steps, text, rows)


def _sign_pick(text: str, state: dict, steps: list[str]):
    rows = cart_rows(_key(state))
    if not rows:
        return _empty_sign(state, steps, text)
    token = re.sub(r"^(?:sign|checkout)\s+", "", text.strip(), flags=re.I)
    unit = _pick_saved(rows, token)
    if unit is None:
        return _finish(
            "Reply with one saved apartment number.\n" + _saved_list(rows),
            state,
            steps,
            text,
        )
    return _move_to_sign(unit, state, steps, text, rows)


def _move_to_sign(unit: str, state: dict, steps: list[str], text: str, rows: list[dict] | None = None):
    if _active(state):
        state["phase"] = "menu"
        return _finish(
            "End the current lease before signing a different home. Reply end lease. "
            "Your saved apartments are still saved.",
            state,
            steps,
            text,
        )
    shown = _saved_list(rows or cart_rows(_key(state)))
    drop_cart(_key(state), unit)
    state["checkout_unit"] = unit
    steps.append("Manager selected " + ", ".join(plan_tools("checkout lease")) + ".")
    steps.append(f"Moved {unit} from saved to sign.")
    intro = (
        f"{shown}\n"
        f"I removed {unit} from your saved list and started the lease for that apartment."
    )
    row = tenant_profile(int(state["tenant_id"])) if state.get("tenant_id") else None
    if row and row.get("phone") and not state.get("phone"):
        state["phone"] = row["phone"]
    if row and row.get("email") and not state.get("email"):
        state["email"] = row["email"]
    if not state.get("phone"):
        state["phase"] = "checkout_phone"
        return _finish(intro + " What phone number should I put on the lease?", state, steps, text)
    if not state.get("email"):
        state["phase"] = "checkout_email"
        return _finish(intro + " What email should I put on the lease?", state, steps, text)
    return _sign(state, steps, text, intro)


def _checkout_phone(text: str, state: dict, steps: list[str]):
    if not looks_like_phone(text):
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Use a 10-digit phone number.", state, steps, text)
    state["phone"] = text
    state["phase"] = "checkout_email"
    return _finish("What email should I put on the lease?", state, steps, text)


def _checkout_email(text: str, state: dict, steps: list[str]):
    if EMAIL_RE.fullmatch(text) is None:
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("That is not an email address.", state, steps, text)
    state["email"] = text
    return _sign(state, steps, text)


def _sign(state: dict, steps: list[str], text: str, intro: str = ""):
    unit = state.get("checkout_unit") or ""
    home = home_by_code(unit)
    if home is None or (home.get("status") or "available") != "available":
        state["phase"] = "results"
        return _finish("That home is no longer available.", state, steps, text)
    if _active(state):
        state["phase"] = "menu"
        return _finish("End the current lease before signing a different home.", state, steps, text)
    start = date.today().isoformat()
    end = (date.today() + timedelta(days=365)).isoformat()
    try:
        tenant_id = insert_tenant(
            f"{state['first']} {state['last']}",
            unit,
            state["phone"],
            state["email"],
        )
    except ValueError as exc:
        state["phase"] = "results"
        return _finish(str(exc), state, steps, text)
    row = tenant_profile(tenant_id) or {}
    with connect() as conn:
        conn.execute(
            "UPDATE tenants SET lease_start = ?, lease_end = ? WHERE id = ?",
            (start, end, tenant_id),
        )
    lease_id = write_lease(
        tenant_id=tenant_id,
        user_id=row.get("user_id"),
        unit_code=unit,
        building=str(home.get("building") or ""),
        city=str(home.get("city") or ""),
        state=str(home.get("state") or ""),
        start_date=start,
        end_date=end,
        monthly_rent=int(home.get("rent") or 0),
        status="active",
        pets="see preference",
        parking="yes" if home.get("parking_ok") else "no",
    )
    mark_status(unit, "leased")
    clear_unit_from_carts(unit)
    push(
        "checkout",
        f"Lease {lease_id} signed for {state['first']} {state['last']} at {unit}.",
        _key(state),
    )
    state["tenant_id"] = tenant_id
    state["apartment"] = unit
    state["phase"] = "menu"
    steps.append(f"Signed lease {lease_id}.")
    others = ""
    try:
        others = missed_homes(
            str(state.get("city") or home.get("city") or ""),
            str(state.get("state") or home.get("state") or ""),
            int(home.get("rent") or 0),
            int(home.get("sqft") or 0),
            unit,
        )
    except Exception:
        others = ""
    extra = f" {others}" if others else ""
    prefix = (intro + " ") if intro else ""
    return _finish(
        f"{prefix}Lease {lease_id} is signed for {unit} in {home.get('building')}, floor {home.get('floor')}. "
        f"Rent ${home.get('rent')}. Deposit ${home.get('rent')}. Notice 20 days. Termination fee on this form is $0 "
        f"if you later reply end lease. {_profile(tenant_id)} {_menu()}{extra}",
        state, steps, text,
    )


def _end_confirm(text: str, state: dict, steps: list[str]):
    if text.lower() == "menu":
        state["phase"] = "menu"
        return _finish(_menu(), state, steps, text)
    if text != "END":
        if is_off_topic(text):
            return _refuse(state, steps, text)
        return _finish("Reply END to terminate with a $0 fee, or menu.", state, steps, text)
    if not _active(state):
        state["phase"] = "shop_city"
        return _finish("There is no active lease to end. What city and state should I search?", state, steps, text)
    row = tenant_profile(int(state["tenant_id"])) or {}
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    with connect() as conn:
        conn.execute("UPDATE tenants SET lease_end = ? WHERE id = ?", (yesterday, state["tenant_id"]))
    home = home_by_code(str(row.get("apartment") or "")) or {}
    lease_id = write_lease(
        tenant_id=int(state["tenant_id"]),
        user_id=row.get("user_id"),
        unit_code=str(row.get("apartment") or ""),
        building=str(home.get("building") or "Harbor and Pine"),
        city=str(home.get("city") or ""),
        state=str(home.get("state") or ""),
        start_date=str(row.get("lease_start") or ""),
        end_date=yesterday,
        monthly_rent=int(home.get("rent") or 0),
        status="terminated",
    )
    if home:
        mark_status(str(row.get("apartment") or ""), "available")
    state["phase"] = "after_end"
    steps.append("Terminated the lease with a $0 fee.")
    return _finish(
        f"Lease ended with a $0 termination fee. Record {lease_id}. The home is available again. "
        "Reply shop to look at homes, or stop.",
        state, steps, text,
    )


def _after_end(text: str, state: dict, steps: list[str]):
    if text.lower() == "shop":
        state["phase"] = "shop_city"
        return _finish("What city and state?", state, steps, text)
    if text.lower() == "stop":
        return _finish("All right. Type start over whenever you want a new conversation.", state, steps, text)
    if is_off_topic(text):
        return _refuse(state, steps, text)
    return _finish("Reply shop, or stop.", state, steps, text)
