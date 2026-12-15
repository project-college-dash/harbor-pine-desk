"""One random city for the rest of a chat session.

The pick, the search, and the chat note run on a background thread so the
resident can type a name while that work is still going. Later questions
about restaurants, culture, food, or places stay on that one city.
"""

from __future__ import annotations

import json
import os
import random
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from nightdesk.city_catalog import CITIES
from nightdesk.db import connect

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except Exception:
    pass

CATEGORIES = (
    (
        "points of interest",
        "points of interest around {city}, {country} and nearby areas",
    ),
    (
        "culture",
        "culture of {country} languages spoken traditional culture in {city}",
    ),
    (
        "clothing",
        "traditional wear and what local people wear most in {city}, {country}",
    ),
    (
        "food",
        "local food culture in {city}, {country} and top 10 recipe names with ingredients only",
    ),
    (
        "festivals",
        "top 5 biggest cultural festivals in {country} and which month they happen",
    ),
)

# A single ordinary word that is also a catalog city. Ignore it unless the
# country is written too, so "nice restaurants" is not read as Nice, France.
AMBIGUOUS = {
    "nice",
    "split",
    "cong",
    "bled",
    "mana",
    "thame",
    "leon",
    "hue",
    "oia",
    "vik",
}

_lock = threading.Lock()
_started: set[str] = set()
_memory: dict[str, tuple[str, str]] = {}


def ensure_tables() -> None:
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS city_sessions (
              session_id TEXT PRIMARY KEY,
              city TEXT NOT NULL,
              country TEXT NOT NULL,
              status TEXT NOT NULL,
              brief TEXT NOT NULL DEFAULT '',
              shown INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS city_search (
              id INTEGER PRIMARY KEY,
              session_id TEXT NOT NULL,
              category TEXT NOT NULL,
              query TEXT NOT NULL,
              content TEXT NOT NULL,
              urls TEXT NOT NULL,
              created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_city_search_session ON city_search(session_id)")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _skip() -> bool:
    return os.getenv("NIGHTDESK_SKIP_LIVE") == "1"


def begin(session_id: str) -> None:
    """Start the three-step explore job. Returns immediately."""
    sid = str(session_id or "").strip()
    if not sid:
        return
    with _lock:
        if sid in _started:
            return
        _started.add(sid)
    threading.Thread(target=_job, args=(sid,), name="nightdesk-explore", daemon=True).start()


def focus(session_id: str) -> tuple[str, str] | None:
    """The city locked to this session, from memory or the saved row."""
    sid = str(session_id or "").strip()
    if not sid:
        return None
    with _lock:
        picked = _memory.get(sid)
    if picked:
        return picked
    try:
        ensure_tables()
        with connect() as conn:
            row = conn.execute(
                "SELECT city, country FROM city_sessions WHERE session_id = ?",
                (sid,),
            ).fetchone()
    except Exception:
        return None
    if row is None or not str(row["city"] or "").strip():
        return None
    pair = (str(row["city"]), str(row["country"]))
    with _lock:
        _memory[sid] = pair
        _started.add(sid)
    return pair


def other_city(text: str, city: str) -> tuple[str, str] | None:
    """A catalog city named in the text that is not the session city."""
    folded = " " + re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()) + " "
    current = " ".join(city.casefold().split())
    ranked = sorted(CITIES, key=lambda item: len(item[0]), reverse=True)
    for name, country in ranked:
        token = " ".join(name.casefold().split())
        if not token or token == current:
            continue
        if f" {token} " not in folded:
            continue
        if " " not in token and token in AMBIGUOUS and country.casefold() not in folded:
            continue
        return name, country
    return None


def take_ready(session_id: str) -> str:
    """Return the explore note once, after the background job has saved it."""
    sid = str(session_id or "").strip()
    if not sid:
        return ""
    try:
        ensure_tables()
        with _lock:
            with connect() as conn:
                row = conn.execute(
                    "SELECT brief, status, shown FROM city_sessions WHERE session_id = ?",
                    (sid,),
                ).fetchone()
                if row is None or str(row["status"]) != "ready" or int(row["shown"] or 0):
                    return ""
                cur = conn.execute(
                    "UPDATE city_sessions SET shown = 1, updated_at = ? WHERE session_id = ? AND shown = 0",
                    (_now(), sid),
                )
                if int(cur.rowcount or 0) != 1:
                    return ""
                return str(row["brief"] or "")
    except Exception:
        return ""


def _pad_urls(urls: list[str], city: str, country: str, category: str) -> list[str]:
    wiki = quote(city.replace(" ", "_"))
    query = quote(f"{category} {city} {country}")
    pads = [
        f"https://en.wikipedia.org/wiki/{wiki}",
        f"https://en.wikivoyage.org/wiki/{wiki}",
        f"https://www.google.com/search?q={query}",
    ]
    kept: list[str] = []
    seen: set[str] = set()
    for url in list(urls) + pads:
        clean = str(url or "").strip()
        if not clean.startswith("http") or clean in seen:
            continue
        seen.add(clean)
        kept.append(clean)
    return kept[:8]


def _search_live(query: str) -> tuple[str, list[str]]:
    if _skip():
        return "", []
    key = (os.getenv("SERPER_API_KEY") or "").strip()
    if key:
        try:
            response = httpx.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": key, "Content-Type": "application/json"},
                json={"q": query, "num": 6},
                timeout=12.0,
            )
            response.raise_for_status()
            organic = response.json().get("organic") or []
        except (httpx.HTTPError, ValueError, TypeError):
            organic = []
        if organic:
            blocks = []
            urls = []
            for item in organic[:6]:
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("snippet") or "").strip()
                url = str(item.get("link") or "").strip()
                if url.startswith("http"):
                    urls.append(url)
                blocks.append("\n".join(part for part in (title, snippet, url) if part))
            return "\n\n".join(block for block in blocks if block), urls
    try:
        from nightdesk.live_tools import web_search

        hits, _error = web_search(query, limit=6)
    except Exception:
        return "", []
    blocks = []
    urls = []
    for hit in hits:
        if hit.url:
            urls.append(hit.url)
        blocks.append("\n".join(part for part in (hit.title, hit.snippet, hit.url) if part))
    return "\n\n".join(block for block in blocks if block), urls


def _fallback_text(category: str, city: str, country: str) -> str:
    notes = {
        "points of interest": (
            f"Points of interest in and around {city}, {country} are listed through the links below. "
            "Ask for a neighborhood, a museum, a walk, or a viewpoint in this city."
        ),
        "culture": (
            f"Culture notes for {country}, including languages spoken around {city}, are in the links below. "
            "Ask which languages are used and how people greet each other."
        ),
        "clothing": (
            f"Traditional clothing and everyday dress in {city}, {country} are in the links below. "
            "Ask what people wear most, or what is worn for a festival."
        ),
        "food": (
            f"Local food in {city}, {country}, including recipe names and their ingredients, is in the links below. "
            "Ask for a dish and its ingredients."
        ),
        "festivals": (
            f"Cultural festivals in {country}, and the month each one happens, are in the links below. "
            f"Ask which five festivals matter most around {city}."
        ),
    }
    return notes.get(category, f"Notes for {city}, {country}.")


def _save_section(session_id: str, category: str, query: str, content: str, urls: list[str]) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO city_search (session_id, category, query, content, urls, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, category, query[:300], content[:8000], json.dumps(urls), _now()),
        )


def _esc(text: str) -> str:
    import html
    return html.escape(str(text or ""), quote=True)


def _fold(title: str, body: str) -> str:
    """Closed by default. A click on the heading opens it, and the next click closes it."""
    return f"<details><summary>{_esc(title)}</summary><div>{body}</div></details>"


def _link(url: str) -> str:
    raw = str(url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return _esc(raw)
    safe = _esc(raw)
    return f'<a href="{safe}">{safe}</a>'


def _render_saved(city: str, country: str, sections: list[dict]) -> str:
    place = f"{_esc(city)}, {_esc(country)}"
    parts = [
        f"<p>You can explore {place} in this chat.</p>",
        "<p>I picked this one city for this session and saved a search for points of interest, culture, clothing, food, and festivals. "
        "Apartment maintenance and home search still work for any city. Restaurant, culture, food, and place questions stay on this city. "
        "Each heading below is closed. Click a heading to open it, and click it again to close it.</p>",
    ]
    for section in sections:
        lines = [_esc(line) for line in str(section["content"] or "")[:900].splitlines() if line.strip()]
        body = "<br>".join(lines)
        links = "".join(f"<li>{_link(url)}</li>" for url in list(section["urls"] or [])[:6])
        if links:
            body += f"<p><strong>Sources</strong></p><ul>{links}</ul>"
        parts.append(_fold(str(section["category"]).title(), body))
    parts.append(
        f"<p>You can keep talking with me about restaurants, points of interest, reviews, food, culture, clothing, and festivals in {place} only.</p>"
    )
    return "\n".join(parts)


def _job(session_id: str) -> None:
    city, country = random.choice(CITIES)
    with _lock:
        _memory[session_id] = (city, country)
    stamp = _now()
    try:
        ensure_tables()
        with connect() as conn:
            conn.execute(
                """
                INSERT INTO city_sessions (session_id, city, country, status, brief, shown, created_at, updated_at)
                VALUES (?, ?, ?, 'searching', '', 0, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                  city = excluded.city,
                  country = excluded.country,
                  status = 'searching',
                  updated_at = excluded.updated_at
                """,
                (session_id, city, country, stamp, stamp),
            )
        sections = []
        for category, template in CATEGORIES:
            query = template.format(city=city, country=country)
            content, urls = _search_live(query)
            urls = _pad_urls(urls, city, country, category)
            if not content.strip():
                content = _fallback_text(category, city, country)
            _save_section(session_id, category, query, content, urls)
            sections.append({"category": category, "content": content, "urls": urls})
        brief = _render_saved(city, country, sections)
        with connect() as conn:
            conn.execute(
                """
                UPDATE city_sessions
                SET status = 'ready', brief = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (brief, _now(), session_id),
            )
    except Exception:
        brief = (
            f"You can explore {city}, {country} in this chat. "
            "The search could not be saved just now. Ask again about this city only."
        )
        try:
            ensure_tables()
            with connect() as conn:
                conn.execute(
                    """
                    INSERT INTO city_sessions (session_id, city, country, status, brief, shown, created_at, updated_at)
                    VALUES (?, ?, ?, 'ready', ?, 0, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                      status = 'ready', brief = excluded.brief, updated_at = excluded.updated_at
                    """,
                    (session_id, city, country, brief, stamp, _now()),
                )
        except Exception:
            return


def _saved_context(session_id: str) -> str:
    try:
        ensure_tables()
        with connect() as conn:
            rows = conn.execute(
                """
                SELECT category, content, urls FROM city_search
                WHERE session_id = ? ORDER BY id
                """,
                (session_id,),
            ).fetchall()
    except Exception:
        return ""
    blocks = []
    for row in rows:
        urls = []
        try:
            urls = json.loads(row["urls"] or "[]")
        except json.JSONDecodeError:
            urls = []
        blocks.append(
            f"{row['category']}\n{str(row['content'] or '')[:1200]}\n"
            + "\n".join(str(url) for url in urls[:4])
        )
    return "\n\n".join(blocks)[:5000]


def _template(question: str, city: str, country: str) -> str:
    """Detailed instruction for the next model. A hazy question is not sent through as-is."""
    asked = " ".join((question or "").split())
    place = f"{city}, {country}"
    q = asked.casefold()
    if any(word in q for word in ("point of interest", "points of interest", "things to do", "sightseeing", "attraction", "poi")):
        if city.casefold() == "agra":
            landmarks = (
                " Highlight top landmarks including the Taj Mahal, Agra Fort, Fatehpur Sikri, "
                "Mehtab Bagh, and Itimad-ud-Daulah, and group them into a logical route."
            )
        else:
            landmarks = " Highlight the best-known landmarks in that city and group them into a logical route."
        return (
            f"Create a curated 1-day sightseeing itinerary for {place} "
            "tailored for a traveler interested in history and photography."
            + landmarks
            + " For each point of interest, include the best time of day for photography "
            "(such as sunrise or sunset viewpoints), ticket/entry tips, and practical advice "
            "for a first-time international visitor. "
            f"The resident asked: {asked}. Stay inside {place} only."
        )
    if any(word in q for word in ("food", "recipe", "eat", "dish", "cuisine", "ingredient")):
        return (
            f"Describe the local food of {place} for a first-time visitor. "
            "Name the best-known dishes, then give recipe names with ingredients only, not cooking steps. "
            "Say where in the city a visitor would try them. "
            f"The resident asked: {asked}. Stay inside {place} only."
        )
    if any(word in q for word in ("wear", "clothing", "clothes", "dress")):
        return (
            f"Describe what people wear in {place}, both traditional clothing and everyday dress. "
            "Say what a visitor should wear for the weather and for a religious or historic site. "
            f"The resident asked: {asked}. Stay inside {place} only."
        )
    if any(word in q for word in ("festival", "festivals")):
        return (
            f"Name the biggest cultural festivals in {country} and the month each one happens. "
            f"Say which of them a visitor in {city} can actually see. "
            f"The resident asked: {asked}. Stay inside {place} only."
        )
    if any(word in q for word in ("culture", "language", "languages")):
        return (
            f"Explain the culture and languages of {place}. "
            "Include how people greet each other and one custom a first-time visitor should know. "
            f"The resident asked: {asked}. Stay inside {place} only."
        )
    return (
        f"Answer in detailed English about {place} only. The resident asked: {asked}. "
        "Include practical details a first-time visitor would need. Do not switch to any other city."
    )


def _usable_instruction(text: str, city: str) -> bool:
    cleaned = " ".join((text or "").split())
    if len(cleaned) < 80 or city.casefold() not in cleaned.casefold():
        return False
    lead = cleaned[:48].casefold()
    return not lead.startswith(("we need", "i need", "let me", "the user", "okay", "sure,", "first i"))


def expand_query(question: str, city: str, country: str) -> tuple[str, dict]:
    """Rewrite a hazy question into the exact user message the next model receives.

    The live comparison chose the library mix in prompting.py over DSPy.
    """
    from nightdesk.prompting import compose_message

    detailed = compose_message(question, city, country)
    meta = {
        "client": "",
        "model": "",
        "seconds": 0.0,
        "live": False,
        "text": detailed,
        "raw": detailed,
        "rewriter": "python_library_mix",
    }
    return detailed, meta


def _shape(payload: dict):
    from pydantic import BaseModel, Field

    class CityAnswer(BaseModel):
        headline: str
        summary: str
        highlights: list[str] = Field(default_factory=list)
        full_response: str

    raw = json.dumps(payload, ensure_ascii=False)
    message = type("M", (), {"content": raw})()
    choice = type("C", (), {"message": message, "finish_reason": "stop"})()
    response = type("R", (), {"choices": [choice]})()
    from instructor.mode import Mode
    from instructor.v2.core.response import process_response

    return process_response(response, response_model=CityAnswer, stream=False, mode=Mode.JSON)


def _payload_from_text(text: str, city: str, country: str) -> dict:
    from nightdesk.llm import unwrap_model_text

    full = unwrap_model_text(text) or f"Notes for {city}, {country}."
    lines = [line.strip("- ").strip() for line in full.splitlines() if line.strip()]
    highlights = lines[:4] or [f"Ask a follow-up about {city}, {country}."]
    lead = " ".join(full.split())
    if len(lead) > 220:
        lead = lead[:217].rstrip() + "..."
    return {
        "headline": f"{city}, {country}",
        "summary": lead,
        "highlights": highlights,
        "full_response": full,
    }


def _render(sent: str, original: str, city: str, country: str) -> str:
    from nightdesk.llm import show_model_exchange

    return show_model_exchange(sent, original, f"{city}, {country}")


def explore_reply(text: str, session_id: str, city: str, country: str) -> tuple[str, dict]:
    """Library-mix rewrite, then one model answer about this city only."""
    rewritten, _rewrite_meta = expand_query(text, city, country)
    context = _saved_context(session_id)
    sent = rewritten
    if context:
        sent += "\n\nSaved search notes:\n" + context
    instructions = (
        f"You are the Harbor and Pine desk. Answer only about {city}, {country}. "
        "Follow the user message and reply with the final answer only. "
        "Do not describe your plan. Do not mention a different city."
    )
    meta = {"client": "", "model": "", "seconds": 0.0, "live": False}
    original = ""
    if not _skip():
        from nightdesk.llm import ask_model, unwrap_model_text

        _parsed, client, model, raw, seconds = ask_model(
            "city",
            instructions,
            sent[:6000],
            max_tokens=700,
        )
        original = unwrap_model_text(raw)
        if original:
            meta = {"client": client, "model": model, "seconds": seconds, "live": bool(client)}
    return _render(sent, original, city, country), meta


def main() -> None:
    import sys
    import tempfile
    import time

    os.environ["NIGHTDESK_SKIP_LIVE"] = "1"
    folder = Path(tempfile.mkdtemp())
    import nightdesk.db as db

    db.DB_PATH = folder / "explore.db"
    # python -m runs this file as __main__. The chat imports the package
    # module, so the test has to drive that same module.
    if __name__ == "__main__":
        import nightdesk.city_explore as explore
    else:
        explore = sys.modules[__name__]
    if len(explore.CITIES) != 383:
        raise SystemExit(f"FAILED catalog {len(explore.CITIES)}")
    if len({pair[0].casefold() + "|" + pair[1].casefold() for pair in explore.CITIES}) != 383:
        raise SystemExit("FAILED duplicate catalog rows")
    print("pass -> 383 cities", flush=True)
    sid = "explore-session-1"
    started = time.perf_counter()
    explore.begin(sid)
    if time.perf_counter() - started > 0.5:
        raise SystemExit("FAILED begin blocked")
    brief = ""
    for _ in range(50):
        brief = explore.take_ready(sid)
        if brief:
            break
        time.sleep(0.05)
    if not brief:
        raise SystemExit("FAILED explore brief was not ready")
    picked = explore.focus(sid)
    if not picked or f"{picked[0]}, {picked[1]}" not in brief:
        raise SystemExit(f"FAILED brief city {picked}")
    if "explore" not in brief.lower():
        raise SystemExit("FAILED brief does not invite exploration")
    if brief.count("<details>") != 5 or brief.count("<summary>") != 5 or "<details open" in brief:
        raise SystemExit("FAILED search headings are not collapsed")
    with connect() as conn:
        rows = conn.execute(
            "SELECT category, urls FROM city_search WHERE session_id = ?",
            (sid,),
        ).fetchall()
    if len(rows) != 5:
        raise SystemExit(f"FAILED search rows {len(rows)}")
    for row in rows:
        urls = json.loads(row["urls"])
        if len(urls) < 3:
            raise SystemExit(f"FAILED urls for {row['category']} {urls}")
        if not all(str(url).startswith("http") for url in urls[:3]):
            raise SystemExit(f"FAILED url shape {row['category']}")
    print(f"pass -> async search saved {picked[0]}, {picked[1]}", flush=True)
    if explore.take_ready(sid):
        raise SystemExit("FAILED brief was shown twice")
    foreign = explore.other_city("restaurants in Paris", picked[0])
    if picked[0].casefold() != "paris" and (not foreign or foreign[0].casefold() != "paris"):
        raise SystemExit(f"FAILED foreign city {foreign}")
    if explore.other_city("nice restaurants nearby", picked[0]) and picked[0].casefold() != "nice":
        raise SystemExit("FAILED ambiguous Nice was treated as a city")
    print("pass -> city guard", flush=True)
    from nightdesk.flow import fresh_state, turn

    state = fresh_state()
    state["session_id"] = sid
    state["phase"] = "first_name"
    sample = "Tokyo" if picked[0].casefold() != "tokyo" else "Kyoto"
    answer, state, _steps = turn(f"restaurants in {sample}", state)
    if picked[0] not in answer or sample not in answer:
        raise SystemExit(answer[:400])
    if state["phase"] != "first_name":
        raise SystemExit(f"FAILED phase changed {state['phase']}")
    print("pass -> other city refused", flush=True)
    answer, state, _steps = turn("what food should I try", state)
    if picked[0] not in answer or "Rewritten question" not in answer or "LLM Original response" not in answer:
        raise SystemExit(answer[:500])
    if answer.count("<details>") < 3 or "Rewriter Response" not in answer:
        raise SystemExit("FAILED city answer was not folded")
    if "llm:" in answer:
        raise SystemExit("FAILED offline city answer claimed a live model")
    print("pass -> city follow-up used the saved city", flush=True)
    agra, _agra_meta = explore.expand_query("what are the points of interest in agra India", "Agra", "India")
    if "Taj Mahal" not in agra or "photography" not in agra.lower() or "Itimad-ud-Daulah" not in agra:
        raise SystemExit(agra[:400])
    print("pass -> library mix expanded a hazy point-of-interest question", flush=True)
    from nightdesk.llm import fold_reply, unwrap_model_text

    hidden = "<think>plan the day</think>\nSunrise at the Taj Mahal is the best photograph."
    if "Taj Mahal" not in unwrap_model_text(hidden):
        raise SystemExit("FAILED thinking tag hid the answer")
    folded = fold_reply("Resolutions", "I cannot invent a phone number.\n1. Shut it off and wait for the vendor.")
    if folded.count("Shut it off and wait for the vendor.") != 1 or "I cannot" not in folded:
        raise SystemExit("FAILED model text was dropped")
    if "<think>" in folded:
        raise SystemExit("FAILED raw thinking tag leaked")
    print("pass -> model text stays visible inside a collapsed heading", flush=True)
    plain = fresh_state()
    answer, plain, _steps = turn("what restaurants are nearby", plain)
    if plain["phase"] != "first_name" or "restaurant" not in answer.lower():
        raise SystemExit(answer[:300])
    print("pass -> shop path still accepts a restaurant question with no session city", flush=True)
    from nightdesk.chat import _who

    if "Everett" not in _who({}):
        raise SystemExit("FAILED blank header has no city")
    if "Seattle" not in _who({"visitor_city": "Seattle"}):
        raise SystemExit("FAILED visitor city missing from header")
    if "Havre" not in _who({"city": "Havre", "state": "MT"}):
        raise SystemExit("FAILED shop city missing from header")
    print("pass -> a city is always on the header", flush=True)
    print("city explore -> passed", flush=True)


if __name__ == "__main__":
    main()
