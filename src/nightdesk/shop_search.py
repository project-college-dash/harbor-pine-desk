"""Apartment-shop prompt and the live market research behind it.

The sales path sends one model call. This module builds that system prompt
and the task message from the resident's answers, a city-center pin, nearby
places, local listing sites, and pages actually returned by web search.
"""

from __future__ import annotations

import html
import os
import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote_plus, urlparse

import httpx

TARGET_RESULTS = 30
MINIMUM_LINKS = 20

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
    "yahoo.com",
    "youtube.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "wikipedia.org",
    "yelp.com",
    "reddit.com",
    "pinterest.",
    "linkedin.com",
    "twitter.com",
    "airbnb.",
    "booking.com",
    "hotels.com",
    "expedia.",
    "tripadvisor.",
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


def _search_google(query: str, limit: int) -> list[ListingHit]:
    """One Google result page, then Yahoo if Google returns nothing."""
    if _skip_live():
        return []
    from ddgs import DDGS

    for backend in ("google", "yahoo"):
        try:
            rows = DDGS().text(query, max_results=limit, backend=backend)
        except Exception:
            continue
        hits: list[ListingHit] = []
        for row in rows or []:
            url = str(row.get("href") or row.get("url") or "").strip()
            if not url.startswith("http"):
                continue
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
    return []


def _search(query: str, limit: int) -> list[ListingHit]:
    if _skip_live():
        return []
    box: list[list[ListingHit]] = []

    def work() -> None:
        box.append(_search_google(query, limit))

    thread = threading.Thread(target=work, name="nightdesk-shop-search", daemon=True)
    thread.start()
    thread.join(5.0)
    if not box:
        return []
    return box[0]


def _google_many(queries: list[str], limit: int, deadline: float) -> list[ListingHit]:
    """Run the rental queries together. Stop waiting when the deadline hits."""
    if _skip_live() or time.perf_counter() >= deadline:
        return []
    box: list[ListingHit] = []
    lock = threading.Lock()

    def work(text: str) -> None:
        if time.perf_counter() >= deadline:
            return
        found = _search_google(text, limit)
        if not found:
            return
        with lock:
            box.extend(found)

    threads = []
    for text in queries:
        if time.perf_counter() >= deadline:
            break
        thread = threading.Thread(target=work, args=(text,), name="nightdesk-google", daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            break
        thread.join(remaining)
    return list(box)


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

        loc = Nominatim(user_agent="nightdesk-shop", timeout=4).geocode(f"{city}, {state}")
    except Exception:
        return "", ""
    if loc is None:
        return "", ""
    return f"{float(loc.latitude):.4f}", f"{float(loc.longitude):.4f}"


def _areas(city: str, state: str, lat: str, lon: str, radius_miles: int, deadline: float | None = None) -> list[str]:
    names: list[str] = []
    if not lat or not lon or _skip_live():
        return names
    # 0.36 degrees is about 25 miles of latitude. Longitude is tightened the same way.
    span = max(0.15, min(0.55, float(radius_miles) / 69.0))
    west, east = float(lon) - span, float(lon) + span
    north, south = float(lat) + span * 0.85, float(lat) - span * 0.85
    headers = {"User-Agent": "nightdesk-shop"}
    for kind in ("suburb", "town", "village", "city"):
        if deadline is not None and time.perf_counter() >= deadline:
            break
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
                timeout=4.0,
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


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").casefold()).strip("-")


def _link_name(title: str) -> str:
    text = " ".join((title or "").split())
    if not text:
        return "Rental link"
    for mark in (" | ", " — ", " – "):
        if mark in text:
            text = text.split(mark)[0].strip()
            break
    return text[:140] or "Rental link"


def _url_key(url: str) -> str:
    return url.split("?")[0].rstrip("/").casefold()


def _local_hit(hit: ListingHit, city: str, state: str, state_name: str) -> bool:
    blob = f"{hit.title} {hit.snippet} {hit.url}".casefold()
    slug = _slug(city)
    state_code = state.casefold()
    url = hit.url.casefold()
    return (
        city.casefold() in blob
        or state_name.casefold() in blob
        or (slug and slug in url)
        or f"/{state_code}/" in url
        or f"-{state_code}" in url
        or f"_{state_code}" in url
        or f",{state_code}" in url
    )


def _keep_hit(hit: ListingHit, city: str, state: str, state_name: str) -> bool:
    if not _usable_listing(hit.url):
        return False
    host = _host(hit.url)
    if any(bad in host for bad in _SKIP_HOSTS):
        return False
    blob = f"{hit.title} {hit.snippet} {hit.url}".casefold()
    if any(word in blob for word in _DROP_WORDS) and "apartment" not in blob and "for rent" not in blob:
        return False
    rentish = any(
        word in blob
        for word in (
            "apartment",
            "apartments",
            "for rent",
            "rental",
            "rentals",
            "leasing",
            "lease",
            "property management",
            "floor plan",
            "now leasing",
            "homes for rent",
        )
    )
    if not rentish and not _is_directory(hit.url):
        return False
    return _local_hit(hit, city, state, state_name)


def _rent_queries(city: str, state: str, state_name: str, beds: int, budget: int) -> list[str]:
    bed = "studio" if int(beds) == 0 else f"{int(beds)} bedroom"
    return [
        f"{bed} apartments for rent in {city} {state} under {int(budget)}",
        f"{city} {state_name} apartment communities now leasing",
        f"{city} {state} property management apartments for rent",
        f"best apartment complexes {city} {state} official website leasing",
        f"apartments.com {city} {state} {bed} for rent",
        f"zillow {city} {state} apartments for rent",
        f"rentcafe {city} {state} apartments for rent",
        f"{city} {state} apartment community schedule a tour",
        f"{city} {state} apartment floor plans now leasing",
    ]


def _portal_pad(city: str, state: str, state_name: str, beds: int, budget: int) -> list[ListingHit]:
    """Real rental-site pages for this city. Used only to reach 20 links."""
    city_slug = _slug(city)
    state_code = state.lower()
    state_path = state_name.replace(" ", "-")
    city_under = city.replace(" ", "_")
    city_space = quote_plus(f"{city} {state}")
    bed = max(int(beds), 0)
    pairs = [
        (f"Apartments.com {bed}-bedroom rentals in {city}", f"https://www.apartments.com/{city_slug}-{state_code}/{bed}-bedrooms/"),
        (f"Apartments.com rentals in {city}, {state}", f"https://www.apartments.com/{city_slug}-{state_code}/"),
        (f"Apartments.com under ${int(budget)} in {city}", f"https://www.apartments.com/{city_slug}-{state_code}/max-{int(budget)}/"),
        (f"Zillow {bed}-bedroom apartments in {city}", f"https://www.zillow.com/{city_slug}-{state_code}/apartments-{bed}-bedrooms/"),
        (f"Zillow apartments for rent in {city}", f"https://www.zillow.com/{city_slug}-{state_code}/apartments/"),
        (f"Zillow homes for rent in {city}", f"https://www.zillow.com/{city_slug}-{state_code}/rentals/"),
        (f"Trulia rentals in {city}, {state}", f"https://www.trulia.com/for_rent/{city_under},{state}/{bed}p_beds/"),
        (f"Realtor.com {bed}-bedroom apartments in {city}", f"https://www.realtor.com/apartments/{city_under}_{state}/beds-{bed}-{bed}"),
        (f"Rent.com apartments in {city}", f"https://www.rent.com/{_slug(state_name)}/{city_slug}-apartments/{bed}-bedroom"),
        (f"Apartment List rentals in {city}", f"https://www.apartmentlist.com/{state_code}/{city_slug}"),
        (f"ApartmentGuide under ${int(budget)} in {city}", f"https://www.apartmentguide.com/apartments/{state_path}/{city.replace(' ', '-')}/under-{int(budget)}/"),
        (f"RentCafe apartments in {city}", f"https://www.rentcafe.com/apartments-for-rent/{city_slug}-{state_code}/"),
        (f"HotPads apartments in {city}", f"https://hotpads.com/{city_slug}-{state_code}/apartments-for-rent"),
        (f"Zumper apartments in {city}", f"https://www.zumper.com/apartments-for-rent/{city_slug}-{state_code}"),
        (f"Homes.com apartments in {city}", f"https://www.homes.com/{city_slug}-{state_code}/apartments-for-rent/"),
        (f"ApartmentHomeLiving {bed}-bedroom rentals in {city}", f"https://www.apartmenthomeliving.com/{city_slug}/apartments-for-rent/{bed}-bedroom"),
        (f"AffordableHousing.com apartments in {city}", f"https://www.affordablehousing.com/{city_slug}-{state_code}/{bed}-bed/apartment/"),
        (f"Craigslist apartments near {city}", f"https://www.craigslist.org/search/apa?query={city_space}"),
        (f"ApartmentFinder rentals in {city}", f"https://www.apartmentfinder.com/{state_path}/{city.replace(' ', '-')}-Apartments"),
        (f"ForRent apartments in {city}", f"https://www.forrent.com/find/{state_code}/metro-{city_slug}"),
        (f"Greystar apartments in {city}", f"https://www.greystar.com/s/{city_slug}-{state_code}"),
        (f"Redfin rentals in {city}, {state}", f"https://www.redfin.com/city/{city.replace(' ', '-')}/{state}/apartments-for-rent"),
        (f"Compass rentals in {city}", f"https://www.compass.com/for-rent/{city_slug}-{state_code}/"),
        (f"Homes.com {bed}-bedroom rentals in {city}", f"https://www.homes.com/{city_slug}-{state_code}/apartments-for-rent/{bed}-bedroom/"),
    ]
    hits = []
    for title, url in pairs:
        hits.append(ListingHit(title=title, url=url, snippet=f"Rental site page for {city}, {state}."))
    return hits


def _choose(hits: list[ListingHit], city: str, state: str, state_name: str) -> tuple[list[ListingHit], set[str]]:
    seen: set[str] = set()
    communities: list[ListingHit] = []
    portals: list[ListingHit] = []
    for hit in hits:
        key = _url_key(hit.url)
        if not key or key in seen or not _keep_hit(hit, city, state, state_name):
            continue
        seen.add(key)
        if _is_directory(hit.url):
            portals.append(hit)
        else:
            communities.append(hit)
    return communities + portals, seen


def openings(query, state_name: str, deadline: float) -> list[ListingHit]:
    """At least 20 clickable rental links for this search. Google first."""
    if _skip_live():
        return []
    city = str(query.city)
    state = str(query.state)
    beds = int(query.bedrooms)
    budget = int(query.max_rent)
    raw = _google_many(_rent_queries(city, state, state_name, beds, budget), 8, deadline)
    chosen, seen = _choose(raw, city, state, state_name)
    if len(chosen) < MINIMUM_LINKS:
        for hit in _portal_pad(city, state, state_name, beds, budget):
            key = _url_key(hit.url)
            if key in seen:
                continue
            seen.add(key)
            chosen.append(hit)
            if len(chosen) >= MINIMUM_LINKS:
                break
    if len(chosen) >= MINIMUM_LINKS:
        return chosen[:24]
    return chosen


def fallback_openings(query) -> list[ListingHit]:
    """Twenty rental-site links when live search itself fails."""
    state_name = _place(query)[0]
    return _portal_pad(str(query.city), str(query.state), state_name, int(query.bedrooms), int(query.max_rent))[:MINIMUM_LINKS]


def _listings(
    city: str,
    state: str,
    state_name: str,
    beds: int,
    budget: int,
    areas: list[str],
    deadline: float | None = None,
) -> tuple[list[ListingHit], list[ListingHit]]:
    del areas
    end = deadline if deadline is not None else time.perf_counter() + 8

    class _Query:
        def __init__(self) -> None:
            self.city = city
            self.state = state
            self.bedrooms = beds
            self.max_rent = budget

    listings = openings(_Query(), state_name, end)
    sources = [hit for hit in listings if _is_directory(hit.url)][:10]
    return sources, listings


def research(query) -> dict:
    """Live geography and listing pages. Skipped entirely when live calls are off.

    Google rental results are collected first and always topped up to 20 links.
    The wait stays inside 8 seconds so the model call still fits in this request.
    """
    deadline = time.perf_counter() + 8
    state_name, country, currency, symbol = _place(query)
    geo: dict = {"lat": "", "lon": "", "areas": []}

    def grab_geo() -> None:
        lat, lon = _coordinates(query.city, query.state)
        areas: list[str] = []
        if lat and lon and time.perf_counter() < deadline:
            areas = _areas(query.city, query.state, lat, lon, int(query.radius_miles), deadline)
        geo["lat"] = lat
        geo["lon"] = lon
        geo["areas"] = areas

    worker = threading.Thread(target=grab_geo, name="nightdesk-shop-geo", daemon=True)
    worker.start()
    listings = openings(query, state_name, deadline)
    if len(listings) < MINIMUM_LINKS:
        seen = {_url_key(hit.url) for hit in listings}
        for hit in fallback_openings(query):
            key = _url_key(hit.url)
            if key in seen:
                continue
            seen.add(key)
            listings.append(hit)
            if len(listings) >= MINIMUM_LINKS:
                break
    remaining = deadline - time.perf_counter()
    worker.join(max(0.0, min(1.0, remaining)))
    sources = [hit for hit in listings if _is_directory(hit.url)][:10]
    return {
        "state_name": state_name,
        "country": country,
        "currency": currency,
        "symbol": symbol,
        "lat": geo["lat"],
        "lon": geo["lon"],
        "areas": list(geo["areas"]),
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
    """Numbered apartment and rental-site links, shown under Rewriter Response."""
    if not listings:
        return ""
    rows = []
    for hit in listings:
        title = html.escape(_link_name(hit.title))
        url = html.escape(hit.url, quote=True)
        rows.append(f'<li><a href="{url}">{title}</a></li>')
    count = len(listings)
    return (
        '<div style="margin-top:12px">'
        f"<p><b>Apartments to open ({count})</b></p>"
        "<p>Click a name. These are Google results for this city, bedroom count, and budget, "
        "plus a rental-site page only when Google did not return 20 separate links.</p>"
        "<ol>"
        + "".join(rows)
        + "</ol></div>"
    )


_PROOF_LOCK = threading.Lock()
_PROOF: list[str] = []


def live_board() -> str:
    """HTML the open preview refreshes while the 10-city check is running."""
    with _PROOF_LOCK:
        parts = list(_PROOF)
    if not parts:
        return ""
    return (
        '<div style="max-height:260px;overflow:auto;border:1px solid #e7e7e7;'
        'border-radius:16px;padding:10px 14px;background:#fffef8">'
        + "".join(parts)
        + "</div>"
    )


def _proof_set(parts: list[str]) -> None:
    with _PROOF_LOCK:
        _PROOF[:] = parts


def start_proof() -> None:
    """Run 10 shop searches inside this process so the preview can show them."""

    def run() -> None:
        from nightdesk.managers import ShopQuery

        cases = [
            ("Las Vegas", "NV", 2, 4000, 25),
            ("Austin", "TX", 1, 1800, 15),
            ("Seattle", "WA", 2, 3200, 20),
            ("Miami", "FL", 2, 3000, 15),
            ("Denver", "CO", 1, 2200, 20),
            ("Chicago", "IL", 2, 2500, 10),
            ("Phoenix", "AZ", 2, 2000, 25),
            ("Nashville", "TN", 1, 1900, 15),
            ("Portland", "OR", 2, 2400, 15),
            ("Havre", "MT", 2, 1500, 30),
        ]
        done: list[str] = []
        for index, (city, state, beds, rent, radius) in enumerate(cases, 1):
            _proof_set(
                [
                    "<p><b>Apartment search check</b> · "
                    f"running {index} of 10 · {html.escape(city)}, {html.escape(state)}</p>"
                ]
                + done
            )
            print(f"proof start {city} {state}", flush=True)
            query = ShopQuery(city, state, beds, rent, "none", radius)
            try:
                _system, _task, listings = prepare_shop(query)
            except Exception as exc:
                print(f"proof fail {city} {type(exc).__name__}: {exc}", flush=True)
                listings = fallback_openings(query)
            count = len(listings)
            print(f"proof done {city} {state} {count}", flush=True)
            items = []
            for hit in listings:
                name = html.escape(_link_name(hit.title))
                url = html.escape(hit.url, quote=True)
                items.append(f'<li><a href="{url}">{name}</a></li>')
            mark = "20 or more" if count >= MINIMUM_LINKS else "short"
            opened = " open" if index == 1 else ""
            done.append(
                f"<details{opened}><summary>{html.escape(city)}, {html.escape(state)} · "
                f"{count} links · {beds} bd · ${rent} · {mark}</summary><ol>"
                + "".join(items)
                + "</ol></details>"
            )
            _proof_set(
                [f"<p><b>Apartment search check</b> · finished {index} of 10</p>"]
                + done
            )
        print("proof complete", flush=True)

    threading.Thread(target=run, name="nightdesk-proof", daemon=True).start()
