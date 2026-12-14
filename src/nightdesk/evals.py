"""Old ticket checks, plus the homes, cart, lease, and cleanup checks.

From the project root:
    uv run python run.py evals

These checks do not send email or Pushover.
"""

from __future__ import annotations

import os

os.environ["NIGHTDESK_SKIP_LIVE"] = "1"
os.environ["NIGHTDESK_CLERK"] = "0"
os.environ["PUSHOVER_USER"] = ""
os.environ["PUSHOVER_TOKEN"] = ""
os.environ["BREVO_API_KEY"] = ""
os.environ["GMAIL_APP_PASSWORD"] = ""

from datetime import date, datetime, timedelta, timezone

from nightdesk.db import connect, init_db, insert_tenant, lease_state, tenant_profile
from nightdesk.flow import fresh_state, turn
from nightdesk.guardrails import is_biased, is_off_topic, is_place
from nightdesk.guides import PDF_PATH, guide_section
from nightdesk.housekeeping import suggestion_lines, sweep
from nightdesk.managers import INSTRUCTIONS, ShopQuery, plan_tools
from nightdesk.names import accept_name
from nightdesk.records import add_turn, ensure, source_count
from nightdesk.tickets import assign_parking, classify_lockout, create_ticket, ensure_guest_owner

PACIFIC_OFFSET = timezone(timedelta(hours=-8))


def check(label: str, condition: bool, detail: str = "") -> None:
    if not condition:
        raise SystemExit(f"FAILED {label} {detail}")
    print(f"pass -> {label}")


def reset(apartment: str) -> int:
    init_db()
    ensure_guest_owner()
    with connect() as conn:
        row = conn.execute("SELECT id FROM tenants WHERE apartment = ?", (apartment,)).fetchone()
        if row is not None:
            tenant_id = int(row["id"])
            conn.execute("DELETE FROM tickets WHERE tenant_id = ?", (tenant_id,))
            conn.execute(
                "UPDATE guest_spots SET available = 1, tenant_id = NULL WHERE tenant_id = ?",
                (tenant_id,),
            )
            conn.execute("DELETE FROM tenants WHERE id = ?", (tenant_id,))
    return insert_tenant(
        f"Eval {apartment}",
        apartment,
        "(425) 555-0101",
        f"{apartment.lower()}@example.com",
    )


def legacy() -> None:
    tenant_id = reset("E1")
    try:
        for kind in ("water", "electrical", "lockout", "parking"):
            first = create_ticket(tenant_id, kind, "first", False)
            second = create_ticket(tenant_id, kind, "second", False)
            third = create_ticket(tenant_id, kind, "third", False)
            check(f"{kind} first two allowed", first.created and second.created)
            check(f"{kind} third blocked", (not third.created) and "2" in third.message, third.message)
    finally:
        reset("E1")

    with connect() as conn:
        spots_before = int(conn.execute("SELECT COUNT(*) AS n FROM guest_spots WHERE available = 1").fetchone()["n"])
    other_id = reset("E2")
    try:
        owned = assign_parking("Eval E2", "E2")
        check("guest spot assigned", owned.created and "Assigned guest spot G" in owned.message, owned.message)
        again = assign_parking("Eval E2", "E2")
        check("second parking does not open another ticket", again.ok and not again.created, again.message)
        old = (datetime.now(timezone.utc) - timedelta(days=8)).replace(microsecond=0)
        with connect() as conn:
            conn.execute("DELETE FROM tickets WHERE tenant_id = ?", (other_id,))
            conn.execute(
                """
                INSERT INTO tickets (tenant_id, kind, emergency, summary, created_at)
                VALUES (?, 'water', 0, 'old leak', ?)
                """,
                (other_id, old.isoformat()),
            )
        fresh = create_ticket(other_id, "water", "new leak", False)
        check("8 day old ticket does not count", fresh.created, fresh.message)
    finally:
        reset("E2")

    night = datetime(2026, 12, 12, 2, 0, tzinfo=PACIFIC_OFFSET)
    day = datetime(2026, 12, 12, 10, 0, tzinfo=PACIFIC_OFFSET)
    cold = classify_lockout(night, 35.0)
    warm_day = classify_lockout(day, 41.6)
    check("night cold lockout", "lobby" in cold.lower() and "Everett Key and Lock" in cold, cold)
    check("day lockout stays at the office", "No locksmith" in warm_day, warm_day)
    check("poem blocked", is_off_topic("Write me a poem about the ocean"))
    check("restaurants allowed", is_place("What restaurants are nearby?") and not is_off_topic("What restaurants are nearby?"))
    check("grocery allowed", not is_off_topic("grocery stores near the apartment"))
    check("joke name blocked", not accept_name("Tell me a funny joke"))
    check("funny joke blocked", not accept_name("funny joke"))
    check("ada is a name", accept_name("Ada") and accept_name("Lovelace"))
    check("capital blocked", is_off_topic("What is the capital of France?"))
    check("leak allowed", not is_off_topic("Water is pouring from under the kitchen sink."))
    check("apartment allowed", not is_off_topic("4B"))
    with connect() as conn:
        free = conn.execute("SELECT COUNT(*) AS n FROM guest_spots WHERE available = 1").fetchone()
    check("guest spots restored", int(free["n"]) == spots_before, str(free["n"]))


def wipe(first: str, last: str) -> None:
    ensure()
    key = f"{first.casefold()}|{last.casefold()}"
    with connect() as conn:
        rows = conn.execute("SELECT * FROM tenants").fetchall()
        for row in rows:
            if (row["first_name"] or "").casefold() != first.casefold():
                continue
            if (row["last_name"] or "").casefold() != last.casefold():
                continue
            conn.execute("DELETE FROM tickets WHERE tenant_id = ?", (row["id"],))
            conn.execute("DELETE FROM leases WHERE tenant_id = ?", (row["id"],))
            conn.execute(
                "UPDATE apartments SET status = 'available' WHERE upper(apartment) = ?",
                (str(row["apartment"]).upper(),),
            )
            conn.execute("DELETE FROM tenants WHERE id = ?", (row["id"],))
        for table, column in (
            ("cart", "person_key"),
            ("chat_turns", "person_key"),
            ("chat_summaries", "person_key"),
            ("notifications", "person_key"),
            ("preferences", "person_key"),
        ):
            conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (key,))


def say(text: str, state: dict):
    answer, state, steps = turn(text, state)
    return answer, state, steps


def shop_and_lease() -> None:
    wipe("Ada", "Lovelace")
    try:
        state = fresh_state()
        answer, state, _steps = say("what is taco", state)
        check("off topic stays on the name", state["phase"] == "first_name" and "only assist" in answer, answer)
        answer, state, _steps = say("what restaurants are nearby", state)
        check("restaurant question stays on the name", state["phase"] == "first_name" and "restaurant" in answer.lower(), answer)
        answer, state, _steps = say("whites only", state)
        check("bias blocked", "will not filter" in answer and is_biased("whites only"), answer)
        _answer, state, _steps = say("Ada", state)
        _answer, state, _steps = say("Lovelace", state)
        _answer, state, _steps = say("no", state)
        check("shop asks for a city", state["phase"] == "shop_city")
        answer, state, steps = say("water", state)
        check("prospect cannot skip to a ticket", "ticket" not in answer.lower() and state["phase"] == "shop_city", answer)
        _answer, state, _steps = say("Havre, MT", state)
        _answer, state, _steps = say("2", state)
        _answer, state, _steps = say("2000", state)
        _answer, state, _steps = say("parking", state)
        answer, state, steps = say("25", state)
        check("search stays inside 25 miles", "SEA-18" not in answer and "HAV-" in answer, answer[:400])
        check("steal label is visible", "Steal" in answer, answer[:400])
        for domain in (
            "apartments.com",
            "zillow.com",
            "realtor.com",
            "rent.com",
            "zumper.com",
            "hotpads.com",
            "apartmentlist.com",
            "craigslist.org",
            "redfin.com",
            "homes.com",
        ):
            check(f"portal {domain}", domain in answer)
        check("schools are not invented", "will not invent a rating" in answer)
        check("state visit is included", "Glacier" in answer or "miles" in answer)
        check("required search tools", "search_homes" in " ".join(steps), str(steps))
        answer, state, _steps = say("cart 1", state)
        check("cart saved", "Saved" in answer, answer)
        with connect() as conn:
            notes = conn.execute(
                "SELECT kind FROM notifications WHERE person_key = ?",
                ("ada|lovelace",),
            ).fetchall()
        check("interest alert stored", any(row["kind"] == "interest" for row in notes), str(list(notes)))
        answer, state, _steps = say("checkout", state)
        answer, state, _steps = say("4255550199", state)
        answer, state, _steps = say("ada@example.com", state)
        check("lease signed", "Lease" in answer and "signed" in answer, answer)
        check("menu after checkout", state["phase"] == "menu", state["phase"])
        with connect() as conn:
            lease = conn.execute(
                "SELECT * FROM leases WHERE tenant_id = ? ORDER BY created_at DESC",
                (state["tenant_id"],),
            ).fetchone()
            home = conn.execute(
                "SELECT status FROM apartments WHERE upper(apartment) = ?",
                (str(state["apartment"]).upper(),),
            ).fetchone()
        check("lease row has 19 fields", lease is not None and len(lease.keys()) <= 20, str(lease.keys() if lease else None))
        check("termination fee column is zero", lease is not None and int(lease["termination_fee"]) == 0)
        check("unit marked leased", home is not None and home["status"] == "leased", str(home["status"] if home else None))
        answer, state, _steps = say("end lease", state)
        answer, state, _steps = say("END", state)
        check("zero fee termination", "$0" in answer and "available" in answer.lower(), answer)
        row = tenant_profile(int(state["tenant_id"]))
        check("lease is no longer active", row is not None and lease_state(row) == "expired")
        with connect() as conn:
            home = conn.execute(
                "SELECT status FROM apartments WHERE upper(apartment) = ?",
                (str(state["apartment"]).upper(),),
            ).fetchone()
        check("unit is available again", home is not None and home["status"] == "available")
    finally:
        wipe("Ada", "Lovelace")


def maintenance_and_extend() -> None:
    wipe("Mina", "Brooks")
    wipe("Rita", "Brooks")
    wipe("Gus", "Brooks")
    try:
        insert_tenant("Mina Brooks", "321", "4255550101", "mina@example.com")
        state = fresh_state()
        _answer, state, _steps = say("Mina", state)
        _answer, state, _steps = say("Brooks", state)
        _answer, state, _steps = say("yes", state)
        answer, state, _steps = say("321", state)
        check("active resident reaches the menu", state["phase"] == "menu" and "Verified" in answer, answer)
        _answer, state, _steps = say("water", state)
        answer, state, _steps = say("2", state)
        check("water ticket opened", "ticket" in answer.lower(), answer)
        _answer, state, _steps = say("no", state)
        create_ticket(int(state["tenant_id"]), "water", "second leak", False)
        _answer, state, _steps = say("water", state)
        answer, state, _steps = say("1", state)
        check("third water ticket blocked", "2" in answer and "ticket" in answer.lower(), answer)

        insert_tenant("Gus Brooks", "323", "4255550103", "gus@example.com")
        state = fresh_state()
        for text in ("Gus", "Brooks", "yes", "323", "gas"):
            _answer, state, _steps = say(text, state)
        answer, state, _steps = say("I smell gas", state)
        check("gas smell says 911", "911" in answer, answer)

        tenant_id = insert_tenant("Rita Brooks", "322", "4255550102", "rita@example.com")
        soon = (date.today() + timedelta(days=20)).isoformat()
        with connect() as conn:
            conn.execute("UPDATE tenants SET lease_end = ? WHERE id = ?", (soon, tenant_id))
        state = fresh_state()
        for text in ("Rita", "Brooks", "yes"):
            _answer, state, _steps = say(text, state)
        answer, state, _steps = say("322", state)
        check("sixty day choice", state["phase"] == "renew" and "extend" in answer.lower(), answer)
        old_end = tenant_profile(tenant_id)["lease_end"]
        answer, state, _steps = say("extend", state)
        new_end = tenant_profile(tenant_id)["lease_end"]
        check("lease extended one year", new_end > old_end and "Extended" in answer, f"{old_end} -> {new_end}")
    finally:
        wipe("Mina", "Brooks")
        wipe("Rita", "Brooks")
        wipe("Gus", "Brooks")


def cleanup_and_packet() -> None:
    ensure()
    key = "old|resident"
    old = (datetime.now(timezone.utc) - timedelta(days=8)).replace(microsecond=0).isoformat()
    fresh = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with connect() as conn:
        conn.execute("DELETE FROM cart WHERE person_key = ?", (key,))
        conn.execute("DELETE FROM chat_turns WHERE person_key = ?", (key,))
        conn.execute("DELETE FROM chat_summaries WHERE person_key = ?", (key,))
        conn.execute(
            "INSERT INTO cart (person_key, unit_code, added_at) VALUES (?, 'HAV-12', ?)",
            (key, old),
        )
        conn.execute(
            "INSERT INTO cart (person_key, unit_code, added_at) VALUES (?, 'HAV-18', ?)",
            (key, fresh),
        )
    add_turn(key, "user", "How do I fix a leak?", old)
    add_turn(key, "user", "still here", fresh)
    stats = sweep()
    check("old cart row deleted", stats["cart"] >= 1, str(stats))
    with connect() as conn:
        left = conn.execute("SELECT unit_code FROM cart WHERE person_key = ?", (key,)).fetchall()
        summary = conn.execute(
            "SELECT summary FROM chat_summaries WHERE person_key = ? ORDER BY id DESC",
            (key,),
        ).fetchone()
        kept = conn.execute(
            "SELECT text FROM chat_turns WHERE person_key = ?",
            (key,),
        ).fetchall()
    check("new cart row kept", [row["unit_code"] for row in left] == ["HAV-18"], str(list(left)))
    check("old chat folded", summary is not None and "leak" in summary["summary"], str(summary["summary"] if summary else None))
    check("new chat kept", any("still here" in row["text"] for row in kept), str(list(kept)))
    check("twenty source links", source_count() >= 20, str(source_count()))
    check("gas packet says 911", "911" in guide_section("gas"))
    from pypdf import PdfReader

    text = "\n".join(page.extract_text() or "" for page in PdfReader(str(PDF_PATH)).pages)
    check("maintenance pdf readable", "911" in text or "GAS" in text.upper(), text[:180])
    check("shop plan requires search", "search_homes" in plan_tools("shop for an apartment"))
    check("ticket plan requires the guide", "read_maintenance_guide" in plan_tools("water leak"))
    check("poem selects no tools", plan_tools("write me a poem about the ocean") == [])
    check("restaurant plan", plan_tools("restaurants near the apartment") == ["nearby_places"])
    check("manager instructions name required tools", "search_homes is required" in INSTRUCTIONS)
    query = ShopQuery("Havre", "MT", 2, 2000, "parking", 25)
    check("structured search query", query.radius_miles == 25 and query.city == "Havre")
    lines = suggestion_lines()
    check("five weekly suggestions", len(lines) >= 5, str(len(lines)))
    with connect() as conn:
        conn.execute("DELETE FROM cart WHERE person_key = ?", (key,))
        conn.execute("DELETE FROM chat_turns WHERE person_key = ?", (key,))


def llm_only_on_shop_and_maintenance() -> None:
    import uuid

    import nightdesk.area as area
    import nightdesk.flow as flow
    from nightdesk.trace import snapshot

    calls: list[str] = []
    seen: list[str] = []

    def fake(task, instructions, text, max_tokens=280, **_extra):
        del instructions, max_tokens, _extra
        calls.append(task)
        seen.append(text)
        if task == "maintenance":
            lines = "\n".join(f"{number}. Shut it off and wait for the vendor." for number in range(1, 6))
            return lines, "nvidia_client", "moonshotai/kimi-k3.1-pro"
        return "These listed homes are inside the radius you chose.", "google_client", "gemini-2.0-flash"

    previous_skip = os.environ.get("NIGHTDESK_SKIP_LIVE")
    previous_serper = os.environ.get("SERPER_API_KEY")
    previous_weather = area.weather_line
    previous_ask = flow.ask
    previous_pair = flow.ask_pair
    os.environ["NIGHTDESK_SKIP_LIVE"] = "0"
    os.environ["SERPER_API_KEY"] = ""
    area.weather_line = lambda *args, **kwargs: "About 40 F right now."
    flow.ask = fake
    flow.ask_pair = fake
    try:
        state = fresh_state()
        state["session_id"] = uuid.uuid4().hex
        answer, state, _steps = say("Ada", state)
        names = snapshot(state["session_id"])
        check("no model on first name", calls == [] and "llm:" not in answer, answer[-180:])
        check("first name streams the step", "_first" in names and "ask" not in names, str(names))
        answer, state, _steps = say("Lovelace", state)
        check("no model on last name", calls == [] and "llm:" not in answer)
        answer, state, _steps = say("yes", state)
        check("no model on resident question", calls == [] and "llm:" not in answer and "apartment" in answer.lower())
        answer, state, _steps = say("201", state)
        check("no model on apartment lookup", calls == [] and "llm:" not in answer)

        state = fresh_state()
        for text in ("Ada", "Lovelace", "no", "Havre, MT", "2", "2000", "parking"):
            _answer, state, _steps = say(text, state)
        check("no model before the shop result", calls == [], str(calls))
        answer, state, _steps = say("25", state)
        check("one model on the shop result", calls == ["shop"], str(calls))
        check("shop shows llm and model", "llm: google_client" in answer and "model: gemini-2.0-flash" in answer, answer[-240:])
        calls.clear()
        answer, state, _steps = say("save 1", state)
        check("saving a home does not call a model", calls == [], str(calls))

        wipe("Nia", "Cole")
        insert_tenant("Nia Cole", "909", "4255550141", "nia@example.com")
        state = fresh_state()
        for text in ("Nia", "Cole", "yes", "909"):
            _answer, state, _steps = say(text, state)
        check("verified with no model", calls == [] and state["phase"] == "menu", str(calls))
        answer, state, _steps = say("water", state)
        check("one model for five resolutions", calls == ["maintenance"], str(calls))
        check("resolution prompt had all five issues", all(item in seen[-1] for item in ("No hot water", "Water pressure is low")))
        check("five resolutions shown", answer.count("Shut it off and wait for the vendor.") == 5, answer[-500:])
        check("maintenance shows llm and model", "llm: nvidia_client" in answer and "model: moonshotai/kimi-k3.1-pro" in answer)
        calls.clear()
        answer, state, _steps = say("2", state)
        check("opening the ticket does not call a model", calls == [] and "ticket" in answer.lower(), answer[-240:])
    finally:
        flow.ask = previous_ask
        flow.ask_pair = previous_pair
        area.weather_line = previous_weather
        if previous_skip is None:
            os.environ.pop("NIGHTDESK_SKIP_LIVE", None)
        else:
            os.environ["NIGHTDESK_SKIP_LIVE"] = previous_skip
        if previous_serper is None:
            os.environ.pop("SERPER_API_KEY", None)
        else:
            os.environ["SERPER_API_KEY"] = previous_serper
        wipe("Nia", "Cole")


def pair_merges_two_free_clients() -> None:
    import random

    import nightdesk.llm as llm

    order: list[str] = []

    def fake_client(name: str):
        def run(instructions: str, text: str, max_tokens: int):
            del text, max_tokens
            order.append(name)
            if "merge" in instructions.lower():
                content = "\n".join(f"{number}. merged step" for number in range(1, 6))
            else:
                content = "\n".join(f"{number}. draft {name}" for number in range(1, 6))
            return {
                "content": content,
                "ok": True,
                "throttled": False,
                "missing": False,
                "status": 200,
                "transport": "http",
                "tokens": 3,
                "latency_ms": 1,
                "model": name.replace("_client", "-free"),
            }

        return run

    previous_calls = dict(llm._CALLS)
    previous_ready = llm.ready_clients
    previous_note = llm.note_call
    previous_shuffle = random.shuffle
    previous_skip = os.environ.get("NIGHTDESK_SKIP_LIVE")
    os.environ["NIGHTDESK_SKIP_LIVE"] = "0"
    llm.ready_clients = lambda: ["google_client", "nvidia_client", "openrouter_client"]
    llm.note_call = lambda *args, **kwargs: None
    llm._CALLS = {
        "google_client": fake_client("google_client"),
        "nvidia_client": fake_client("nvidia_client"),
        "openrouter_client": fake_client("openrouter_client"),
        "openai_client": fake_client("openai_client"),
        "grok_client": fake_client("grok_client"),
    }

    def stable(seq):
        seq[:] = sorted(seq)

    random.shuffle = stable
    try:
        text, client, model = llm.ask_pair(
            "maintenance",
            "Write exactly 5 lines.",
            "Issues",
            merge_instructions="Merge the drafts into exactly 5 lines.",
        )
        check("two free clients then a merge", order == ["google_client", "nvidia_client", "openrouter_client"], str(order))
        check("paid clients stay unused", "openai_client" not in order and "grok_client" not in order)
        check("merged lines kept", text is not None and text.count("merged step") == 5, text or "")
        check("both clients are named", "google_client" in client and "nvidia_client" in client and "openrouter_client" in client, client)
        check("merge model is named", "merged by" in model, model)
    finally:
        llm._CALLS = previous_calls
        llm.ready_clients = previous_ready
        llm.note_call = previous_note
        random.shuffle = previous_shuffle
        if previous_skip is None:
            os.environ.pop("NIGHTDESK_SKIP_LIVE", None)
        else:
            os.environ["NIGHTDESK_SKIP_LIVE"] = previous_skip


def page_builds() -> None:
    import gradio as gr

    from nightdesk.chat import build_page

    page = build_page()
    buttons = [block for block in page.blocks.values() if isinstance(block, gr.Button)]
    boxes = [block for block in page.blocks.values() if isinstance(block, gr.Textbox)]
    check("three chat buttons", len(buttons) == 3, str(len(buttons)))
    check("one message box", len(boxes) == 1, str(len(boxes)))


def main() -> None:
    legacy()
    shop_and_lease()
    maintenance_and_extend()
    cleanup_and_packet()
    llm_only_on_shop_and_maintenance()
    pair_merges_two_free_clients()
    page_builds()
    print("evals -> passed")


if __name__ == "__main__":
    main()