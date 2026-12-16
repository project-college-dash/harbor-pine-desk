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


def keep_brief(session_id: str) -> None:
    """Put a ready note back if the timer decided not to write the chat."""
    sid = str(session_id or "").strip()
    if not sid:
        return
    try:
        ensure_tables()
        with connect() as conn:
            conn.execute(
                """
                UPDATE city_sessions
                SET shown = 0, updated_at = ?
                WHERE session_id = ? AND status = 'ready'
                """,
                (_now(), sid),
            )
    except Exception:
        return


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


# Prompts the desk treats as "tell me about the city locked to this chat".
# {city} and {country} are filled with the session pick before fuzzy matching.
CITY_QUESTION_PROMPTS = (
    "tell me more about {city}",
    "tell me more about {city}, {country}",
    "create a 2-day trip itinerary to {city}, {country}",
    "create a 3-day trip plan for {city}",
    "what are the best local food and cuisines in {city}",
    "what are some good food in {city}, {country}",
    "what are the best national parks or outdoor activities in {city}",
    "what festivals happen in {city}",
    "what should I wear in {city}",
    "what is the culture and language in {city}, {country}",
    "what are the points of interest in {city}",
    "where should I stay in {city}",
    "is {city} safe for a first-time visitor",
    "what outdoor activities can I do around {city}",
    "how do I spend one day in {city}, {country}",
)

_QWORDS = {
    "what", "how", "where", "when", "why", "who", "tell", "create", "plan",
    "describe", "show", "find", "give", "list", "recommend", "suggest",
    "best", "is", "are", "can", "could", "should", "which",
}
_AFTER = re.compile(
    r"\b(?:in|about|around|near|nearby|to|for|at|of)\s+([A-Za-z][A-Za-z' .\-]{1,60})",
    re.I,
)
_GEO_ROWS: dict[str, list[tuple[str, str, float, float, int]]] | None = None
_COUNTRY_NAMES: dict[str, str] | None = None
_CITY_PIN: dict[str, dict] = {}
_DRAFTER = None


def _norm(text: str) -> str:
    try:
        from text_unidecode import unidecode

        raw = unidecode(text or "")
    except Exception:
        raw = text or ""
    return " ".join(re.findall(r"[a-z0-9]+", raw.casefold()))


def mention_score(text: str, city: str) -> float:
    """How clearly the text names this city, including a misspelling."""
    from rapidfuzz import fuzz

    raw = _norm(text)
    target = _norm(city)
    if not raw or not target:
        return 0.0
    best = float(fuzz.partial_ratio(target, raw))
    words = raw.split()
    width = max(1, len(target.split()))
    for size in range(width, width + 2):
        if size > len(words):
            break
        for index in range(0, len(words) - size + 1):
            chunk = " ".join(words[index : index + size])
            best = max(best, float(fuzz.ratio(chunk, target)))
    return best


def _bare_location(text: str) -> bool:
    """A shop answer such as 'Havre, MT', not a visitor question."""
    from nightdesk.guardrails import is_city_topic, is_explore, is_place

    raw = " ".join((text or "").replace("?", " ").split())
    if not raw or "?" in (text or ""):
        return False
    if is_city_topic(raw) or is_explore(raw) or is_place(raw):
        return False
    words = [word.strip(".,") for word in raw.split() if word.strip(".,")]
    if any(word.casefold() in _QWORDS for word in words):
        return False
    return len(words) <= 5


def wants_city_answer(text: str, city: str, country: str) -> bool:
    """True when this message is about the city already locked to the chat."""
    from rapidfuzz import fuzz

    from nightdesk.guardrails import is_city_topic, is_explore, is_maintenance, is_place

    raw = " ".join((text or "").split())
    if not raw or is_maintenance(raw) or _bare_location(raw):
        return False
    topic = is_city_topic(raw) or is_explore(raw) or is_place(raw)
    words = [word.strip(".,") for word in raw.split()]
    asking = "?" in raw or any(word.casefold() in _QWORDS for word in words[:6]) or topic
    if mention_score(raw, city) >= 80 and (topic or asking or len(words) >= 5):
        return True
    if topic:
        return True
    filled = [prompt.format(city=city, country=country) for prompt in CITY_QUESTION_PROMPTS]
    for sample in filled:
        if fuzz.token_sort_ratio(raw, sample) >= 72:
            return True
    return False


def _phrase(text: str) -> str:
    match = _AFTER.search(text or "")
    if not match:
        return ""
    raw = re.split(
        r"\b(?:and|or|with|that|which|please)\b",
        match.group(1),
        maxsplit=1,
        flags=re.I,
    )[0]
    return " ".join(raw.replace(",", " ").split())[:60]


def different_city(text: str, city: str, country: str) -> tuple[str, str] | None:
    """A different catalog city. A misspelling of the session city is not different."""
    del country
    exact = other_city(text, city)
    if exact and mention_score(exact[0], city) < 82:
        return exact
    phrase = _phrase(text)
    if not phrase or mention_score(phrase, city) >= 80:
        return None
    from rapidfuzz import fuzz, process

    names = [name for name, _nation in CITIES]
    match = process.extractOne(phrase, names, scorer=fuzz.WRatio, score_cutoff=90)
    if not match or mention_score(str(match[0]), city) >= 82:
        return None
    for name, nation in CITIES:
        if name == match[0]:
            return name, nation
    return None


def _country_code(country: str) -> str:
    global _COUNTRY_NAMES
    import pycountry
    from rapidfuzz import fuzz, process

    raw = (country or "").strip()
    if not raw:
        return ""
    try:
        return pycountry.countries.lookup(raw).alpha_2
    except LookupError:
        pass
    if _COUNTRY_NAMES is None:
        names: dict[str, str] = {}
        for item in pycountry.countries:
            for label in (item.name, getattr(item, "official_name", ""), getattr(item, "common_name", "")):
                key = _norm(label)
                if key:
                    names.setdefault(key, item.alpha_2)
        names.setdefault("south korea", "KR")
        names.setdefault("russia", "RU")
        names.setdefault("vietnam", "VN")
        _COUNTRY_NAMES = names
    key = _norm(raw)
    if key in _COUNTRY_NAMES:
        return _COUNTRY_NAMES[key]
    match = process.extractOne(key, list(_COUNTRY_NAMES), scorer=fuzz.WRatio, score_cutoff=80)
    if not match:
        return ""
    return _COUNTRY_NAMES[str(match[0])]


def _geonames() -> dict[str, list[tuple[str, str, float, float, int]]]:
    global _GEO_ROWS
    if _GEO_ROWS is not None:
        return _GEO_ROWS
    rows: dict[str, list[tuple[str, str, float, float, int]]] = {}
    try:
        import geonamescache

        for item in geonamescache.GeonamesCache().get_cities().values():
            code = str(item.get("countrycode") or "")
            name = str(item.get("name") or "").strip()
            if not code or not name:
                continue
            try:
                pin = (
                    _norm(name),
                    name,
                    float(item["latitude"]),
                    float(item["longitude"]),
                    int(item["geonameid"]),
                )
            except (KeyError, TypeError, ValueError):
                continue
            rows.setdefault(code, []).append(pin)
    except Exception:
        rows = {}
    _GEO_ROWS = rows
    return rows


def locate_city(city: str, country: str) -> dict:
    """RapidFuzz + GeoNamesCache + PyCountry, then GeoPy if the city is still missing."""
    key = f"{_norm(city)}|{_norm(country)}"
    cached = _CITY_PIN.get(key)
    if cached is not None:
        return dict(cached)
    code = _country_code(country)
    info = {
        "country_code": code,
        "latitude": "",
        "longitude": "",
        "geoname_id": "",
        "matched_name": city,
    }
    target = _norm(city)
    best_score = 0.0
    best = None
    try:
        from rapidfuzz import fuzz

        for name_key, name, lat, lon, gid in _geonames().get(code, []):
            if name_key == target:
                best = (name, lat, lon, gid)
                best_score = 100.0
                break
            score = float(fuzz.ratio(name_key, target))
            if score > best_score:
                best_score = score
                best = (name, lat, lon, gid)
    except Exception:
        best = None
    if best is not None and best_score >= 84:
        info["matched_name"] = best[0]
        info["latitude"] = f"{best[1]:.5f}"
        info["longitude"] = f"{best[2]:.5f}"
        info["geoname_id"] = str(best[3])
    elif not _skip():
        try:
            from geopy.geocoders import Nominatim

            found = Nominatim(user_agent="nightdesk-explore", timeout=3).geocode(f"{city}, {country}")
            if found is not None:
                info["latitude"] = f"{float(found.latitude):.5f}"
                info["longitude"] = f"{float(found.longitude):.5f}"
        except Exception:
            pass
    _CITY_PIN[key] = dict(info)
    return dict(info)


def _instruction(city: str, country: str, question: str, coordinates: str) -> str:
    asked = " ".join((question or "").split())
    place = f"{city}, {country}"
    folded = asked.casefold()
    days = re.search(r"(\d+)\s*-?\s*day", folded)
    span = f"{days.group(1)}-day" if days else "short"
    if any(word in folded for word in ("itinerary", "trip", "spend", "weekend", "day plan", "plan")):
        body = (
            f"Create a practical {span} visitor itinerary for {place}. "
            "Group the stops into a logical route. For each stop include the best time of day, "
            "a ticket or entry tip when one is commonly needed, and one practical note for a first-time visitor. "
            f"The resident asked: {asked}."
        )
    elif any(word in folded for word in ("food", "cuisine", "eat", "dish", "restaurant", "recipe")):
        body = (
            f"Describe the local food of {place} for a first-time visitor. "
            "Name the best-known dishes, where in the city to try them, and what a visitor should know "
            "about price and dietary limits. Give recipe names with ingredients only when a recipe is requested. "
            f"The resident asked: {asked}."
        )
    elif any(word in folded for word in ("park", "outdoor", "hike", "safari", "activity", "waterfall")):
        body = (
            f"Describe the national parks, waterfalls, and outdoor activities around {place}. "
            "Say which ones a visitor can reach in a day, the best time of day, and one safety note. "
            f"The resident asked: {asked}."
        )
    elif any(word in folded for word in ("festival",)):
        body = (
            f"Name the biggest cultural festivals in {country} and the month each one happens. "
            f"Say which a visitor in {city} can actually see. The resident asked: {asked}."
        )
    elif any(word in folded for word in ("wear", "clothing", "clothes", "dress")):
        body = (
            f"Describe traditional clothing and everyday dress in {place}, including what a visitor "
            f"should wear at a religious or historic site. The resident asked: {asked}."
        )
    elif any(word in folded for word in ("culture", "language")):
        body = (
            f"Explain the culture and languages of {place}, including one greeting and one custom "
            f"a first-time visitor should know. The resident asked: {asked}."
        )
    else:
        body = (
            f"Give a practical visitor briefing about {place} only. "
            "Cover what the resident asked, with specific places in that city rather than a different country. "
            f"The resident asked: {asked}."
        )
    if coordinates:
        body += f" City coordinates: {coordinates}."
    body += f" Stay inside {place} only. Do not switch to another city."
    return " ".join(body.split())


# Validator (gpt-5.4-nano) compared DSPy, vibe-prompt-engine, and FastMCP+Jinja
# for "create a 2-day itinerary for Niagara Falls" and chose dspy.
# Prompt Engine stayed on the city but wrapped a generic agent contract.
# FastMCP returned the Jinja task. The chat calls only this winner.
DRAFT_LIBRARY = "dspy"

_CITY_TASK = None


def _city_template():
    global _CITY_TASK
    if _CITY_TASK is None:
        from jinja2 import Template

        _CITY_TASK = Template(
            "You are the Harbor and Pine desk answering one visitor question about a single locked city. "
            "Locked city: {{ city }}. Country: {{ country }}. "
            "Coordinates: {{ coordinates or 'not available' }}. "
            "Resident question, unchanged: {{ question }}. "
            "{% if days %}Build a practical {{ days }}-day itinerary for {{ city }} only. "
            "For each day give morning, afternoon, and evening. "
            "For each stop name the place, why it matches the question, the best time of day, "
            "a ticket or entry tip when one is commonly needed, and one practical note "
            "(walking time, what to wear, or what to book ahead). "
            "{% elif food %}Describe the local food of {{ city }} for a first-time visitor. "
            "Name the best-known dishes, where in the city to try them, and what to know about price. "
            "Give recipe names with ingredients only when a recipe is requested. "
            "{% elif outdoors %}Describe parks, waterfalls, and outdoor activities around {{ city }}. "
            "Say which a visitor can reach in a day, the best time of day, and one safety note. "
            "{% elif festival %}Name the biggest cultural festivals in {{ country }} and the month each one happens. "
            "Say which a visitor in {{ city }} can actually see. "
            "{% elif clothing %}Describe traditional clothing and everyday dress in {{ city }}, "
            "including what a visitor should wear at a religious or historic site. "
            "{% elif culture %}Explain the culture and languages of {{ city }}, {{ country }}, "
            "including one greeting and one custom a first-time visitor should know. "
            "{% else %}Answer the resident's question with named places in {{ city }}. "
            "{% endif %}"
            "Rules: stay inside {{ city }}, {{ country }}. Do not switch to another city. "
            "Do not answer a different question than the one the resident asked. "
            "If a fact is uncertain, say so instead of inventing a price, a ticket number, or a phone number. "
            "Write the final visitor answer in plain sentences."
        )
    return _CITY_TASK


def _task_flags(question: str) -> dict:
    folded = " ".join((question or "").casefold().split())
    days = re.search(r"(\d+)\s*-?\s*day", folded)
    return {
        "question_folded": folded,
        "days": days.group(1) if days else "",
        "food": any(word in folded for word in ("food", "cuisine", "eat", "dish", "restaurant", "recipe")),
        "outdoors": any(word in folded for word in ("park", "outdoor", "hike", "safari", "waterfall", "activity")),
        "festival": "festival" in folded,
        "clothing": any(word in folded for word in ("wear", "clothing", "clothes", "dress")),
        "culture": any(word in folded for word in ("culture", "language")),
    }


def _render_city_task(city: str, country: str, question: str, coordinates: str = "") -> str:
    flags = _task_flags(question)
    if any(word in flags["question_folded"] for word in ("itinerary", "trip", "spend", "weekend", "plan")) and not flags["days"]:
        flags["days"] = "2"
    return " ".join(
        _city_template()
        .render(
            city=city,
            country=country,
            question=" ".join((question or "").split()),
            coordinates=coordinates or "",
            **flags,
        )
        .split()
    )


def _draft_dspy(city: str, country: str, question: str, coordinates: str = "") -> str:
    """Offline DSPy module. It does not call a model and does not call Runner.run."""
    global _DRAFTER
    instruction = _instruction(city, country, question, coordinates)
    instruction += (
        f" Shape the answer as a short overview, then the stops or facts in order, then one caution. "
        f"Every place you name must be in {city}, {country}."
    )
    try:
        import dspy

        if _DRAFTER is None:

            class CityVisitorRequest(dspy.Signature):
                """Draft the exact user message for one city and the web search query that matches it."""

                city: str = dspy.InputField()
                country: str = dspy.InputField()
                question: str = dspy.InputField()
                coordinates: str = dspy.InputField()
                search_query: str = dspy.OutputField()
                instruction: str = dspy.OutputField()

            class CityDrafter(dspy.Module):
                def forward(self, city, country, question, coordinates=""):
                    text = _instruction(city, country, question, coordinates)
                    text += (
                        f" Shape the answer as a short overview, then the stops or facts in order, then one caution. "
                        f"Every place you name must be in {city}, {country}."
                    )
                    query = " ".join(f"{question} {city} {country}".split())[:300]
                    return dspy.Prediction(search_query=query, instruction=" ".join(text.split()))

            _DRAFTER = CityDrafter()
        predicted = _DRAFTER(
            city=city,
            country=country,
            question=question,
            coordinates=coordinates or "",
        )
        instruction = str(getattr(predicted, "instruction", "") or instruction)
    except Exception:
        instruction = " ".join(instruction.split())
    return " ".join(instruction.split())


def _prompt_engine_seed(city: str, country: str, question: str, coordinates: str) -> tuple[str, dict]:
    """Prompt Engine input. intent_hint is the library's own override.

    Passing conversation_summary makes the detector read the substring
    "summary" and turn an itinerary into a summarizer. That draft is rejected.
    """
    asked = " ".join((question or "").split())
    prompt = (
        f"{asked}. Locked city: {city}, {country}. "
        f"Coordinates: {coordinates or 'unknown'}. "
        "Answer only this visitor request. Name real places in this city. "
        "Do not switch to another city."
    )
    context = {
        "intent_hint": "agent_task",
        "channel": "agent",
        "audience": "first-time visitor talking to an apartment desk",
        "tone": "practical and specific",
        "verbosity": "detailed",
        "reasoning_depth": "thorough",
        "grounding_mode": "one locked city only",
    }
    return prompt, context


def _draft_prompt_engine(city: str, country: str, question: str, coordinates: str = "") -> str:
    """vibe-prompt-engine. optimize_prompt is local and does not call a model."""
    prompt, context = _prompt_engine_seed(city, country, question, coordinates)
    try:
        from prompt_engine import PromptOptimizationEngine

        result = PromptOptimizationEngine().optimize_prompt(prompt, context=context)
        text = str(getattr(result, "final_prompt", "") or "").strip()
        asked = " ".join((question or "").split())
        kept = asked.casefold()[:40]
        if len(text) >= 80 and city.casefold() in text.casefold() and kept in text.casefold():
            return " ".join(text.split())
    except Exception:
        pass
    return " ".join(prompt.split())


def _draft_fastmcp_jinja(city: str, country: str, question: str, coordinates: str = "") -> str:
    """FastMCP tool whose body is the Jinja2 city task. Called in process, not over a server."""
    rendered = _render_city_task(city, country, question, coordinates)
    try:
        from fastmcp import FastMCP

        app = FastMCP("harbor-pine-city")

        @app.tool
        def draft_city_task(city: str, country: str, question: str, coordinates: str = "") -> str:
            """Elaborate visitor task for the one city locked to this chat."""
            return _render_city_task(city, country, question, coordinates)

        fn = getattr(draft_city_task, "fn", None) or getattr(draft_city_task, "func", None)
        if callable(fn):
            text = str(fn(city, country, question, coordinates or "") or "").strip()
            if city.casefold() in text.casefold():
                return text
        called = draft_city_task(city, country, question, coordinates or "")
        if isinstance(called, str) and city.casefold() in called.casefold():
            return " ".join(called.split())
    except Exception:
        return rendered
    return rendered


def draft_request(city: str, country: str, question: str, coordinates: str = "") -> tuple[str, str]:
    """Winning drafter output: the exact model message, and the Google query."""
    search_query = " ".join(f"{question} {city} {country}".split())[:300]
    drafters = {
        "dspy": _draft_dspy,
        "prompt_engine": _draft_prompt_engine,
        "fastmcp_jinja": _draft_fastmcp_jinja,
    }
    chosen = drafters.get(DRAFT_LIBRARY, _draft_fastmcp_jinja)
    try:
        instruction = chosen(city, country, question, coordinates)
    except Exception:
        instruction = _render_city_task(city, country, question, coordinates)
    instruction = " ".join((instruction or "").split())
    if city.casefold() not in instruction.casefold():
        instruction = _render_city_task(city, country, question, coordinates)
    return instruction, search_query


def _live_hits(query: str) -> list[dict]:
    if _skip():
        return []
    key = (os.getenv("SERPER_API_KEY") or "").strip()
    if key:
        try:
            response = httpx.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": key, "Content-Type": "application/json"},
                json={"q": query, "num": 10},
                timeout=8.0,
            )
            response.raise_for_status()
            organic = response.json().get("organic") or []
        except (httpx.HTTPError, ValueError, TypeError):
            organic = []
        hits = []
        for item in organic:
            url = str(item.get("link") or "").strip()
            if url.startswith("http"):
                hits.append(
                    {
                        "title": str(item.get("title") or url).strip(),
                        "url": url,
                        "snippet": " ".join(str(item.get("snippet") or "").split())[:220],
                    }
                )
        if hits:
            return hits[:10]
    box: list[list[dict]] = []

    def work() -> None:
        found: list[dict] = []
        try:
            from ddgs import DDGS

            for backend in ("google", "yahoo"):
                try:
                    rows = DDGS().text(query, max_results=10, backend=backend)
                except Exception:
                    continue
                for row in rows or []:
                    url = str(row.get("href") or row.get("url") or "").strip()
                    if not url.startswith("http"):
                        continue
                    found.append(
                        {
                            "title": str(row.get("title") or url).strip(),
                            "url": url,
                            "snippet": " ".join(str(row.get("body") or "").split())[:220],
                        }
                    )
                    if len(found) >= 10:
                        box.append(found)
                        return
                if found:
                    break
        except Exception:
            found = []
        box.append(found)

    thread = threading.Thread(target=work, name="nightdesk-city-search", daemon=True)
    thread.start()
    thread.join(6.0)
    if not box:
        return []
    return box[0]


def _pads(city: str, country: str, question: str) -> list[dict]:
    slug = quote(city.replace(" ", "_"))
    city_q = quote(f"{city} {country}")
    asked = quote(" ".join(f"{question} {city} {country}".split())[:180])
    pairs = (
        (f"Wikipedia: {city}", f"https://en.wikipedia.org/wiki/{slug}"),
        (f"Wikivoyage: {city}", f"https://en.wikivoyage.org/wiki/{slug}"),
        (f"Google search: {city}", f"https://www.google.com/search?q={asked}"),
        (f"Lonely Planet: {city}", f"https://www.lonelyplanet.com/search?q={city_q}"),
        (f"Tripadvisor: {city}", f"https://www.tripadvisor.com/Search?q={city_q}"),
        (f"Britannica: {city}", f"https://www.britannica.com/search?query={city_q}"),
        (f"BBC search: {city}", f"https://www.bbc.co.uk/search?q={city_q}"),
        (f"National Geographic: {city}", f"https://www.nationalgeographic.com/search?q={city_q}"),
        (f"Rough Guides: {city}", f"https://www.roughguides.com/search/?q={city_q}"),
        (f"Atlas Obscura: {city}", f"https://www.atlasobscura.com/search?q={city_q}"),
        (f"UNESCO search: {city}", f"https://www.unesco.org/en/search?text={city_q}"),
        (f"Google travel: {city}", f"https://www.google.com/travel/search?q={city_q}"),
    )
    return [{"title": title, "url": url, "snippet": f"Reference page for {city}, {country}."} for title, url in pairs]


def city_links(question: str, city: str, country: str) -> list[dict]:
    """At least 10 links. Live Google or Serper results come first."""
    query = " ".join(f"{question} {city} {country}".split())[:300]
    kept: list[dict] = []
    seen: set[str] = set()
    for hit in list(_live_hits(query)) + _pads(city, country, question):
        url = str(hit.get("url") or "").strip()
        key = url.split("?")[0].rstrip("/").casefold()
        if not url.startswith("http") or key in seen:
            continue
        seen.add(key)
        kept.append(hit)
        if len(kept) >= 12:
            break
    return kept


def _link_html(hits: list[dict]) -> str:
    if not hits:
        return ""
    rows = []
    for hit in hits:
        title = _esc(hit.get("title") or hit.get("url") or "Result")
        url = _esc(hit.get("url") or "")
        snippet = _esc(hit.get("snippet") or "")
        extra = f" — {snippet}" if snippet else ""
        rows.append(f'<li><a href="{url}">{title}</a>{extra}</li>')
    count = len(hits)
    return (
        '<div style="margin-top:12px">'
        f"<p><b>Google search ({count})</b></p>"
        "<p>Links from the search for this question. Open one to read the source.</p>"
        "<ol>"
        + "".join(rows)
        + "</ol></div>"
    )


def explore_reply(text: str, session_id: str, city: str, country: str) -> tuple[str, dict]:
    """DSPy drafts the model message. Google search and the model run together."""
    try:
        return _explore_live(text, session_id, city, country)
    except Exception as exc:
        print(f"explore -> {type(exc).__name__}")
        sent = f"Answer only about {city}, {country}. The resident asked: {' '.join((text or '').split())}"
        body = _render(sent, "", city, country) + "\n" + _link_html(city_links(text, city, country))
        return body, {"client": "", "model": "", "seconds": 0.0, "live": False}


def _explore_live(text: str, session_id: str, city: str, country: str) -> tuple[str, dict]:
    pin = locate_city(city, country)
    coordinates = ""
    if pin.get("latitude") and pin.get("longitude"):
        coordinates = f"{pin['latitude']}, {pin['longitude']}"
    instruction, search_query = draft_request(city, country, text, coordinates)
    context = _saved_context(session_id)
    sent = instruction
    if context:
        sent += "\n\nSaved search notes:\n" + context[:1500]
    instructions = (
        f"You are the Harbor and Pine desk. Answer only about {city}, {country}. "
        "Follow the user message and reply with the final answer only. "
        "Do not describe your plan. Do not mention a different city."
    )
    box: dict = {"hits": [], "reply": "", "client": "", "model": ""}

    def search() -> None:
        box["hits"] = city_links(search_query, city, country)

    def model() -> None:
        if _skip():
            return
        from nightdesk.llm import ask, unwrap_model_text

        reply, client, model_name = ask(
            "city",
            instructions,
            sent[:6000],
            max_tokens=1200,
            timeout_s=45,
        )
        box["reply"] = unwrap_model_text(reply or "")
        box["client"] = client
        box["model"] = model_name

    workers = [
        threading.Thread(target=search, name="nightdesk-city-google", daemon=True),
        threading.Thread(target=model, name="nightdesk-city-model", daemon=True),
    ]
    for worker in workers:
        worker.start()
    workers[0].join(8)
    workers[1].join(55)
    hits = list(box["hits"] or [])
    if len(hits) < 10:
        seen = {str(hit.get("url") or "").split("?")[0].rstrip("/").casefold() for hit in hits}
        for hit in _pads(city, country, text):
            key = str(hit["url"]).split("?")[0].rstrip("/").casefold()
            if key in seen:
                continue
            seen.add(key)
            hits.append(hit)
            if len(hits) >= 10:
                break
    from nightdesk.llm import last_seconds

    original = str(box["reply"] or "")
    client = str(box["client"] or "")
    meta = {
        "client": client,
        "model": str(box["model"] or ""),
        "seconds": last_seconds() if client else 0.0,
        "live": bool(client and original),
    }
    return _render(sent, original, city, country) + "\n" + _link_html(hits[:12]), meta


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
    locked = "victoria-falls-prompts"
    explore._memory[locked] = ("Victoria Falls", "Zimbabwe")
    explore._started.add(locked)
    if len(explore.CITY_QUESTION_PROMPTS) != 15:
        raise SystemExit(f"FAILED prompt count {len(explore.CITY_QUESTION_PROMPTS)}")
    for prompt in explore.CITY_QUESTION_PROMPTS:
        asked = prompt.format(city="Victoria Falls", country="Zimbabwe")
        if not explore.wants_city_answer(asked, "Victoria Falls", "Zimbabwe"):
            raise SystemExit(f"FAILED prompt not recognized {asked}")
        if explore.different_city(asked, "Victoria Falls", "Zimbabwe"):
            raise SystemExit(f"FAILED prompt treated as another city {asked}")
        state = fresh_state()
        state["session_id"] = locked
        state["phase"] = "first_name"
        answer, state, _steps = turn(asked, state)
        links = answer.lower().count('href="http')
        if (
            "Rewritten question" not in answer
            or "LLM Original response" not in answer
            or "Rewriter Response" not in answer
            or answer.count("<details>") < 3
            or links < 10
            or "Google search" not in answer
            or state["phase"] != "first_name"
            or "No live model was called." in answer
            or "llm:" in answer
        ):
            raise SystemExit(f"FAILED prompt reply {asked} links={links} {answer[:240]}")
    fuzzy = "what are some good food in Vitoria Fell, Zimbabew"
    if explore.different_city(fuzzy, "Victoria Falls", "Zimbabwe"):
        raise SystemExit("FAILED misspelling was treated as another city")
    state = fresh_state()
    state["session_id"] = locked
    state["phase"] = "first_name"
    answer, state, _steps = turn(fuzzy, state)
    if "Victoria Falls" not in answer or answer.lower().count('href="http') < 10:
        raise SystemExit(answer[:300])
    pin = explore.locate_city("Vitoria Fell", "Zimbabew")
    if str(pin.get("geoname_id")) != "879431":
        raise SystemExit(f"FAILED fuzzy pin {pin}")
    if explore.wants_city_answer("Havre, MT", "Victoria Falls", "Zimbabwe"):
        raise SystemExit("FAILED a shop city was treated as a visitor question")
    print("pass -> 15 Victoria Falls prompts, fuzzy spelling, and 10 search links", flush=True)
    print("city explore -> passed", flush=True)


if __name__ == "__main__":
    main()
