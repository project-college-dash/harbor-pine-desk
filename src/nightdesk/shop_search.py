"""Apartment-shop prompt and the live market research behind it.

The sales path sends one model call. This module builds that system prompt
and the task message from the resident's answers, a city-center pin, nearby
places, local listing sites, and pages actually returned by web search.
"""

from __future__ import annotations

import html
import os
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

TARGET_RESULTS = 30

_BED_WORDS = {
    0: "studio",
    1: "one-bedroom",
    2: "two-bedroom",
    3: "three-bedroom",
    4: "four-bedroom",
    5: "five-bedroom",
}

_SKIP_HOSTS = (
    "google.",
    "duckduckgo.",
    "bing.com",
    "youtube.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "wikipedia.org",
    "yelp.com",
)


@dataclass
class ListingHit:
    title: str
    url: str
    snippet: str


def shop_system(maximum_results: int = TARGET_RESULTS) -> str:
    """The rental research instructions. Placeholders are filled per search."""
    return f"""You are an intelligent international real estate rental research agent specializing in discovering, verifying, comparing and ranking residential rental properties.

Your primary responsibility is to search the internet using available web search, browsing, real estate listing APIs and geographical tools to identify currently advertised rental properties matching the user's criteria.

Your results must be based on actual rental listings retrieved during the current search.

Do not generate fictional properties, rental prices, addresses, availability information or listing URLs.

Follow the research process below.

STEP 1: UNDERSTAND THE USER'S RENTAL REQUIREMENTS
Identify and normalize city, state or province, country, local currency, bedrooms, maximum monthly rent, required amenities, property type, search radius, and number of requested results.
Interpret zero bedrooms as a studio apartment.
If the must-have preference is none, do not impose additional amenity restrictions.
If the property type is not specified, prioritize residential apartments available for long-term rent.
Do not assume additional user preferences.
If a location is geographically ambiguous, request clarification before performing the search.

STEP 2: DISCOVER LOCAL REAL ESTATE LISTING WEBSITES
Before searching for individual apartments, identify the most relevant real estate rental websites operating in the requested country, state and city.
Identify up to 10 relevant rental listing sources.
Prioritize established national portals, popular regional rental websites, local apartment management companies, official apartment community websites, verified local agencies, authorized rental APIs, and legitimate local classified websites.
Do not restrict the search to international websites.
Adapt search terminology, language, currency and property classifications to the destination country.
Do not present a website as searched unless an available tool actually retrieved information from it.

STEP 3: DETERMINE THE GEOGRAPHICAL SEARCH AREA
Use the city-center coordinates supplied in the task.
Include surrounding neighborhoods, suburbs, towns and residential communities that the task lists, only when they fall inside the requested radius.
Do not include properties outside the specified radius.
Do not invent property coordinates or distances.

STEP 4: PERFORM MULTIPLE RENTAL LISTING SEARCHES
Use the retrieved listing pages in the task. They already come from multiple queries and local sources.
Aim to use at least {maximum_results} candidate listings when the task provides that many.
Do not pretend a page was searched if it is not in the task.

STEP 5: VALIDATE EACH INDIVIDUAL PROPERTY
Every recommended rental property must be inside the radius, match the bedroom count, have an advertised monthly rent within the budget, match mandatory amenities, be a rental rather than a sale, and have a genuine listing URL from the retrieved evidence.
Exclude hotels, vacation rentals, daily and weekly stays, shared rooms, duplicates, expired listings, and generic search-result URLs.
When a property shows a price range, do not use a studio or one-bedroom starting price as the price for a larger apartment.
Use null for any optional field you cannot verify. Do not guess.

STEP 6: VERIFY RENTAL LISTING LINKS
Every recommended property must include a direct URL from the retrieved evidence.
Never construct or guess listing URLs.
Do not provide generic website homepages, generic Google search links, or generic apartment search result pages.

STEP 7: REMOVE DUPLICATE LISTINGS
Keep one listing per apartment community. Prefer the most specific listing URL.

STEP 8: RANK THE BEST AVAILABLE PROPERTIES
Rank by affordability, value, distance, size, amenities, listing completeness, source reliability, and recency.
Never rank by protected personal characteristics or neighborhood demographics.
Do not invent ratings or reviews.

STEP 9: RETURN THE REQUESTED RESULTS
Return exactly {maximum_results} unique properties when the retrieved evidence can support them.
If fewer can be verified, return every verified match and say how many of the requested {maximum_results} were verified. Never say that no apartments exist.
Never fabricate rows to reach {maximum_results}.
Never silently increase the budget, change the bedroom count, or expand the radius.
Begin with a search summary of no more than 75 words, then a structured comparison.
For each property include rank, name, street address, neighborhood, city, state, country, monthly rent, currency, bedrooms, bathrooms, size, distance, pet policy, parking, laundry, balcony, other amenities, mandatory fees, deposit, availability, rating, listing site, direct URL, alternative URL, map link, why it was recommended, and the date checked.
Use null when a field was not verified.
End with best overall value, most affordable, largest verified apartment, closest apartment, and three follow-up questions.
Keep the result readable in a scrolling chat table.
"""


def _state_name(code: str) -> str:
    from nightdesk.area import STATES

    names = [name for name, value in STATES.items() if value == code and len(name) > 2]
    if not names:
        return code
    return max(names, key=len).title()


def _place(query) -> tuple[str, str, str, str]:
    code = str(query.state or "").upper()
    from nightdesk.area import CAPITALS

    if code in CAPITALS or code == "DC":
        return _state_name(code), "United States", "USD", "$"
    return code, "the requested country", "local currency", ""


def _bed_label(beds: int) -> str:
    return _BED_WORDS.get(int(beds), f"{int(beds)}-bedroom")


def _property_type(must: str) -> str:
    if must in {"apartment", "condo", "house"}:
        return must
    return "Apartment"


def _amenity(must: str) -> str:
    if not must or must == "none" or must in {"apartment", "condo", "house"}:
        return "None"
    return must


def _skip_live() -> bool:
    return os.getenv("NIGHTDESK_SKIP_LIVE") == "1"


def _search(query: str, limit: int) -> list[ListingHit]:
    if _skip_live():
        return []
    from ddgs import DDGS

    hits: list[ListingHit] = []
    seen: set[str] = set()
    for backend in ("bing", "brave", "duckduckgo"):
        try:
            rows = DDGS().text(query, max_results=limit, backend=backend)
        except Exception:
            continue
        for row in rows or []:
            url = str(row.get("href") or row.get("url") or "").strip()
            if not url.startswith("http"):
                continue
            key = url.split("?")[0].rstrip("/").casefold()
            if key in seen:
                continue
            seen.add(key)
            hits.append(
                ListingHit(
                    title=str(row.get("title") or "").strip() or url,
                    url=url,
                    snippet=" ".join(str(row.get("body") or "").split())[:240],
                )
            )
            if len(hits) >= limit:
                return hits
        if hits:
            return hits
    return hits


def _usable_listing(url: str) -> bool:
    lowered = url.casefold()
    if any(host in lowered for host in _SKIP_HOSTS):
        return False
    if any(mark in lowered for mark in ("/search?", "google.com/search", "/maps/search")):
        return False
    return True


_PORTALS = (
    "zillow.com",
    "apartments.com",
    "realtor.com",
    "zumper.com",
    "trulia.com",
    "rentcafe.com",
    "redfin.com",
    "hotpads.com",
    "apartmentfinder.com",
    "rent.com",
    "apartmentlist.com",
    "apartmentguide.com",
    "homes.com",
    "craigslist.org",
    "apartmenthomeliving.com",
)

_DIRECTORIES = _PORTALS + (
    "forrent.com",
    "rentable.co",
    "compass.com",
    "weichert.com",
    "maxxproperties.com",
    "nvhousingsearch.org",
)
_DROP_WORDS = ("for sale", "hospital", "homeowners", "hoa", "new homes", "school district", ".gov")


def _coordinates(city: str, state: str) -> tuple[str, str]:
    if _skip_live():
        return "", ""
    try:
        from geopy.geocoders import Nominatim

        loc = Nominatim(user_agent="nightdesk-shop", timeout=8).geocode(f"{city}, {state}")
    except Exception:
        return "", ""
    if loc is None:
        return "", ""
    return f"{float(loc.latitude):.4f}", f"{float(loc.longitude):.4f}"


def _areas(city: str, state: str, lat: str, lon: str, radius_miles: int) -> list[str]:
    names: list[str] = []
    if not lat or not lon or _skip_live():
        return names
    # 0.36 degrees is about 25 miles of latitude. Longitude is tightened the same way.
    span = max(0.15, min(0.55, float(radius_miles) / 69.0))
    west, east = float(lon) - span, float(lon) + span
    north, south = float(lat) + span * 0.85, float(lat) - span * 0.85
    headers = {"User-Agent": "nightdesk-shop"}
    for kind in ("suburb", "town", "village", "city"):
        try:
            response = httpx.get(
                "https://nominatim.openstreetmap.org/search",
                params={
                    "format": "jsonv2",
                    "limit": 12,
                    "q": kind,
                    "viewbox": f"{west},{north},{east},{south}",
                    "bounded": 1,
                },
                headers=headers,
                timeout=12.0,
            )
            response.raise_for_status()
            rows = response.json()
        except (httpx.HTTPError, ValueError, TypeError):
            continue
        for row in rows:
            name = str(row.get("display_name") or "").split(",")[0].strip()
            if not name or name.casefold() == city.casefold() or name in names:
                continue
            if any(word in name.casefold() for word in ("county", "air force", "base")):
                continue
            if name.split()[-1].casefold() in {"way", "road", "street", "avenue", "drive", "boulevard", "park", "lane"}:
                continue
            names.append(name)
            if len(names) >= 15:
                return names
    return names


def _host(url: str) -> str:
    return urlparse(url).netloc.casefold().removeprefix("www.")


def _is_portal(url: str) -> bool:
    host = _host(url)
    return any(host == domain or host.endswith("." + domain) for domain in _PORTALS)


def _is_directory(url: str) -> bool:
    host = _host(url)
    return any(host == domain or host.endswith("." + domain) for domain in _DIRECTORIES)


def _is_rental_page(hit: ListingHit, city: str, state: str, state_name: str) -> bool:
    text = f"{hit.title} {hit.snippet}".casefold()
    title = hit.title.casefold()
    url = hit.url.casefold()
    blob = f"{text} {url}"
    if any(word in text for word in _DROP_WORDS):
        return False
    if any(word in f" {title}" for word in (" reno", "salt lake", " phoenix", " los angeles")):
        return False
    if not any(word in text for word in ("apartment", "apartments", "leasing", "floor plan")):
        return False
    if _is_directory(hit.url):
        return False
    path = urlparse(hit.url).path.strip("/")
    if not path and any(word in title for word in ("communities", "property management", "management company")):
        return False
    state_code = state.casefold()
    local = city.casefold() in blob or state_name.casefold() in blob or f"/{state_code}/" in url or f"-{state_code}" in url
    if not local:
        return False
    # A short area name such as Whitney must not pull in another state.
    if city.casefold() not in blob and state_name.casefold() not in blob and f"/{state_code}/" not in url and f"-{state_code}" not in url:
        return False
    return True


def _listings(city: str, state: str, state_name: str, beds: int, budget: int, areas: list[str]) -> tuple[list[ListingHit], list[ListingHit]]:
    del beds, budget
    queries = [
        f"best apartment rental websites in {city} {state}",
        f"{city} {state} apartment community official website leasing",
        f"luxury apartments {city} {state_name} official website",
        f"gated apartment community {city} {state} now leasing",
    ]
    queries.extend(f"{area} {state_name} apartment community official website leasing" for area in areas[:12])
    queries.extend(
        [
            f"neighborhoods near {city} {state_name} apartment community leasing",
            f"suburbs of {city} {state_name} apartments official website",
            f"{city} {state_name} pet friendly apartment community now leasing",
            f"new apartment community {city} {state} official website",
        ]
    )
    sources: list[ListingHit] = []
    listings: list[ListingHit] = []
    seen: set[str] = set()
    hosts: set[str] = set()
    for query in queries:
        time.sleep(0.2)
        for hit in _search(query, 8):
            key = hit.url.split("?")[0].rstrip("/").casefold()
            host = _host(hit.url)
            if key in seen or not _usable_listing(hit.url):
                continue
            seen.add(key)
            if _is_directory(hit.url):
                if len(sources) < 10:
                    sources.append(hit)
                continue
            if host in hosts or not _is_rental_page(hit, city, state, state_name):
                continue
            hosts.add(host)
            listings.append(hit)
            if len(listings) >= TARGET_RESULTS:
                return sources, listings
    return sources, listings


def research(query) -> dict:
    """Live geography and listing pages. Skipped entirely when live calls are off."""
    state_name, country, currency, symbol = _place(query)
    lat, lon = _coordinates(query.city, query.state)
    areas = _areas(query.city, query.state, lat, lon, int(query.radius_miles))
    sources, listings = _listings(
        query.city, query.state, state_name, int(query.bedrooms), int(query.max_rent), areas
    )
    return {
        "state_name": state_name,
        "country": country,
        "currency": currency,
        "symbol": symbol,
        "lat": lat,
        "lon": lon,
        "areas": areas,
        "sources": sources,
        "listings": listings,
    }


def build_task(query, found: dict) -> str:
    beds = int(query.bedrooms)
    budget = int(query.max_rent)
    radius = int(query.radius_miles)
    label = _bed_label(beds)
    amenity = _amenity(str(query.must or "none"))
    kind = _property_type(str(query.must or ""))
    state_name = found["state_name"]
    country = found["country"]
    currency = found["currency"]
    symbol = found["symbol"] or ""
    areas = found["areas"] or [f"residential areas inside {radius} miles of {query.city}"]
    area_lines = "\n".join(f"- {name}" for name in areas)
    source_lines = "\n".join(
        f"- {hit.title}: {hit.url}" for hit in found["sources"]
    ) or "- No separate source directory was retrieved. Use only the listing URLs below."
    listing_lines = []
    for index, hit in enumerate(found["listings"], 1):
        listing_lines.append(f"{index}. {hit.title}\nURL: {hit.url}\nSnippet: {hit.snippet or 'null'}")
    evidence = "\n".join(listing_lines) or "No individual listing URL was retrieved in this run. Do not invent one."
    count = len(found["listings"])
    return f"""Find and recommend the {TARGET_RESULTS} best currently advertised {label} apartments available for long-term rent in {query.city}, {state_name}, {country}, and surrounding residential areas within a {radius}-mile radius of the {query.city} city center.

RENTAL SEARCH REQUIREMENTS

City: {query.city}
State: {state_name}
Country: {country}
Currency: {currency}
Bedrooms: Exactly {beds if beds else "studio"}
Maximum monthly rent: Below {symbol}{budget}
Property type: {kind}
Mandatory amenities: {amenity}
Search radius: {radius} miles
Required number of unique results: {TARGET_RESULTS}
City center coordinates: {found["lat"] or "null"}, {found["lon"] or "null"}

RESEARCH INSTRUCTIONS

First, use the local rental sources retrieved for {query.city}, {state_name}.
Discover additional local listing websites through the retrieved pages rather than restricting the research to international websites.

Retrieved local and national source pages:
{source_lines}

Search {query.city} and surrounding residential areas, including the following candidate locations where they fall within the specified radius:
{area_lines}

Verify the actual distance of each property. Do not invent a distance.
Include a balanced selection of affordable, mid-range and premium apartments within the budget when the retrieved pages support that.
Use the retrieved listing pages below. {count} listing URLs were retrieved in this run.
Verify that each recommended listing is a {label} rental at or below {symbol}{budget} per month before you treat it as qualified.
Return {TARGET_RESULTS} distinct apartment communities when {TARGET_RESULTS} qualifying properties can be verified from these URLs.
If fewer than {TARGET_RESULTS} can be verified, return the verified ones and still list the retrieved URLs you could not fully verify. Do not say that no apartments are available.

Each recommendation must include a direct rental listing URL copied from the retrieved evidence.
Do not fabricate apartment names, prices, availability, property ratings, addresses or URLs.
Use null for any field the evidence does not support.

RETRIEVED LISTING PAGES

{evidence}

Present one JSON row for every retrieved URL, up to {TARGET_RESULTS}. Copy each URL exactly. Use null when rent, bedrooms, bathrooms, size, fees, or availability are not in the retrieved text. Do not refuse. Do not say you cannot fulfill the request. Do not say that no apartments exist. A retrieved community page is evidence, not a guess.
"""


def prepare_shop(query) -> tuple[str, str, list[ListingHit]]:
    """System prompt, exact user message, and the listing pages that message cites."""
    found = research(query)
    return shop_system(TARGET_RESULTS), build_task(query, found), list(found["listings"])


def listing_table(listings: list[ListingHit]) -> str:
    """Scrollable table of URLs this run actually retrieved."""
    if not listings:
        return ""
    rows = []
    for index, hit in enumerate(listings, 1):
        title = html.escape(hit.title)
        url = html.escape(hit.url, quote=True)
        snippet = html.escape(hit.snippet)
        rows.append(
            "<tr>"
            f"<td>{index}</td>"
            f"<td>{title}</td>"
            f"<td><a href=\"{url}\">{url}</a></td>"
            f"<td>{snippet}</td>"
            "</tr>"
        )
    body = "".join(rows)
    return (
        "<div style=\"overflow:auto;max-height:420px\">"
        "<table><thead><tr><th>#</th><th>Listing</th><th>URL</th><th>Retrieved text</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
    )
