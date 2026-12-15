"""Build the exact user message sent to a model.

A live comparison picked this mix over DSPy, mcp-prompt-optimizer, and
vibe-prompt-engine. spaCy finds place names, RapidFuzz reads intent and
spelling, GeoPy adds coordinates, SQLite holds local names, Jinja2 writes
the instruction, and Pydantic checks the fields before the message is sent.
"""

from __future__ import annotations

from jinja2 import Template
from pydantic import BaseModel, Field
from rapidfuzz import fuzz, process

_NLP = None
_GEO: dict[str, str] = {}

_SEED = (
    ("Agra", "India", "points of interest", "Taj Mahal, Agra Fort, Fatehpur Sikri, Mehtab Bagh, and Itimad-ud-Daulah"),
    ("Agra", "India", "food", "petha, bedai, mughlai kebabs, dal moth"),
)

_INTENTS = {
    "points of interest": "points of interest sightseeing attractions landmarks things to do",
    "food": "local food dishes cuisine restaurants recipes what to eat",
    "festivals": "festivals holidays celebrations",
    "clothing": "clothing what to wear dress",
    "culture": "culture language customs greetings",
}

_TEMPLATE = Template(
    "Create a practical visitor answer for {{ city }}, {{ country }} only. "
    "Intent: {{ intent }}. The resident asked: {{ original_question }}. "
    "{% if domain_note %}Known local names: {{ domain_note }}. {% endif %}"
    "{% if entities %}Named places in the question: {{ entities }}. {% endif %}"
    "{% if intent == 'points of interest' %}"
    "Write a curated 1-day sightseeing itinerary for a traveler interested in history and photography. "
    "Group the stops into a logical route. For each stop include the best time of day for photography, "
    "ticket or entry tips, and practical advice for a first-time international visitor. "
    "{% elif intent == 'food' %}"
    "Name the best-known dishes, give recipe names with ingredients only, and say where in the city a visitor would try them. "
    "{% elif intent == 'festivals' %}"
    "Name the biggest cultural festivals and the month each one happens, and say which a visitor can see in this city. "
    "{% elif intent == 'clothing' %}"
    "Describe traditional clothing and everyday dress, including what a visitor should wear at a religious or historic site. "
    "{% elif intent == 'culture' %}"
    "Explain the culture and languages, including one greeting and one custom a first-time visitor should know. "
    "{% else %}"
    "Include practical details a first-time visitor needs. "
    "{% endif %}"
    "Do not switch to another city."
    "{% if coordinates %} Coordinates: {{ coordinates }}.{% endif %}"
)


class CityPrompt(BaseModel):
    city: str
    country: str
    intent: str
    original_question: str
    domain_note: str = ""
    entities: str = ""
    coordinates: str = ""
    highlights: list[str] = Field(default_factory=list)


def _nlp():
    global _NLP
    if _NLP is not None:
        return _NLP
    import spacy

    from nightdesk.city_catalog import CITIES

    nlp = spacy.blank("en")
    ruler = nlp.add_pipe("entity_ruler")
    ruler.add_patterns([{"label": "GPE", "pattern": name} for name, _country in CITIES])
    _NLP = nlp
    return nlp


def _intent(question: str) -> str:
    best_label = "general"
    best_score = 0
    for label, prototype in _INTENTS.items():
        score = int(fuzz.token_set_ratio(question, prototype))
        if score > best_score:
            best_label, best_score = label, score
    if best_score < 45:
        return "general"
    return best_label


def _entities(question: str, city: str) -> str:
    try:
        found = [ent.text for ent in _nlp()(question).ents if ent.label_ == "GPE"]
    except Exception:
        return ""
    kept = []
    for name in found:
        if name.casefold() == city.casefold() and name not in kept:
            kept.append(name)
    return ", ".join(kept)


def _spell_hint(question: str, city: str) -> str:
    from nightdesk.city_catalog import CITIES

    names = [pair[0] for pair in CITIES]
    best_name = ""
    best_score = 0
    for token in question.replace(",", " ").split():
        if len(token) < 4:
            continue
        match = process.extractOne(token, names, scorer=fuzz.WRatio)
        if match and int(match[1]) > best_score:
            best_name, best_score = match[0], int(match[1])
    if best_score >= 88 and best_name.casefold() == city.casefold() and best_name not in question:
        return best_name
    return ""


def _coordinates(city: str, country: str) -> str:
    key = f"{city}|{country}".casefold()
    if key in _GEO:
        return _GEO[key]
    found = ""
    try:
        from geopy.geocoders import Nominatim

        loc = Nominatim(user_agent="nightdesk-desk", timeout=4).geocode(f"{city}, {country}")
        if loc is not None:
            found = f"{float(loc.latitude):.4f}, {float(loc.longitude):.4f}"
    except Exception:
        found = ""
    _GEO[key] = found
    return found


def _domain_note(city: str, country: str, intent: str) -> str:
    from nightdesk.db import connect

    try:
        with connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS place_notes (
                    city TEXT NOT NULL,
                    country TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    note TEXT NOT NULL,
                    PRIMARY KEY (city, country, topic)
                )
                """
            )
            conn.executemany(
                "INSERT OR IGNORE INTO place_notes (city, country, topic, note) VALUES (?, ?, ?, ?)",
                _SEED,
            )
            row = conn.execute(
                "SELECT note FROM place_notes WHERE city = ? AND country = ? AND topic = ?",
                (city, country, intent),
            ).fetchone()
    except Exception:
        row = None
    if row is None:
        return ""
    return str(row["note"] or "")


def compose_message(question: str, city: str, country: str) -> str:
    """The exact city instruction passed as the model user message."""
    asked = " ".join((question or "").split())
    intent = _intent(asked)
    note = _domain_note(city, country, intent)
    spelled = _spell_hint(asked, city)
    if spelled and spelled not in note:
        note = f"{note}, {spelled}".strip(", ")
    ctx = CityPrompt(
        city=city,
        country=country,
        intent=intent,
        original_question=asked,
        domain_note=note,
        entities=_entities(asked, city),
        coordinates=_coordinates(city, country),
        highlights=[part.strip() for part in note.split(",") if part.strip()],
    )
    return " ".join(_TEMPLATE.render(**ctx.model_dump()).split())
