"""Free area card: weather, history, schools, food searches, and state visits.

No paid directory. Restaurant lines are search links, not invented rankings.
"""

from __future__ import annotations

import os
from urllib.parse import quote_plus

import httpx

from nightdesk.records import ensure, miles, remember_source, unit_pin

CAPITALS = {
    "AL": ("Montgomery", 32.37, -86.30),
    "AK": ("Juneau", 58.30, -134.42),
    "AZ": ("Phoenix", 33.45, -112.07),
    "AR": ("Little Rock", 34.75, -92.29),
    "CA": ("Sacramento", 38.58, -121.49),
    "CO": ("Denver", 39.74, -104.99),
    "CT": ("Hartford", 41.76, -72.67),
    "DE": ("Dover", 39.16, -75.52),
    "FL": ("Tallahassee", 30.44, -84.28),
    "GA": ("Atlanta", 33.75, -84.39),
    "HI": ("Honolulu", 21.31, -157.86),
    "ID": ("Boise", 43.62, -116.20),
    "IL": ("Springfield", 39.78, -89.65),
    "IN": ("Indianapolis", 39.77, -86.16),
    "IA": ("Des Moines", 41.59, -93.63),
    "KS": ("Topeka", 39.05, -95.68),
    "KY": ("Frankfort", 38.20, -84.87),
    "LA": ("Baton Rouge", 30.45, -91.19),
    "ME": ("Augusta", 44.31, -69.78),
    "MD": ("Annapolis", 38.98, -76.49),
    "MA": ("Boston", 42.36, -71.06),
    "MI": ("Lansing", 42.73, -84.56),
    "MN": ("Saint Paul", 44.95, -93.09),
    "MS": ("Jackson", 32.30, -90.18),
    "MO": ("Jefferson City", 38.58, -92.17),
    "MT": ("Helena", 46.59, -112.04),
    "NE": ("Lincoln", 40.81, -96.70),
    "NV": ("Carson City", 39.16, -119.77),
    "NH": ("Concord", 43.21, -71.54),
    "NJ": ("Trenton", 40.22, -74.74),
    "NM": ("Santa Fe", 35.69, -105.94),
    "NY": ("Albany", 42.65, -73.76),
    "NC": ("Raleigh", 35.78, -78.64),
    "ND": ("Bismarck", 46.81, -100.78),
    "OH": ("Columbus", 39.96, -83.00),
    "OK": ("Oklahoma City", 35.47, -97.52),
    "OR": ("Salem", 44.94, -123.04),
    "PA": ("Harrisburg", 40.27, -76.89),
    "RI": ("Providence", 41.82, -71.41),
    "SC": ("Columbia", 34.00, -81.03),
    "SD": ("Pierre", 44.37, -100.35),
    "TN": ("Nashville", 36.16, -86.78),
    "TX": ("Austin", 30.27, -97.74),
    "UT": ("Salt Lake City", 40.76, -111.89),
    "VT": ("Montpelier", 44.26, -72.58),
    "VA": ("Richmond", 37.54, -77.44),
    "WA": ("Olympia", 47.04, -122.90),
    "WV": ("Charleston", 38.35, -81.63),
    "WI": ("Madison", 43.07, -89.40),
    "WY": ("Cheyenne", 41.14, -104.82),
    "DC": ("Washington", 38.91, -77.04),
}

VISITS = {
    "AL": (("Gulf Shores", 30.25, -87.70), ("USS Alabama", 30.68, -88.02), ("Birmingham Civil Rights Institute", 33.52, -86.81)),
    "AK": (("Denali", 63.11, -151.19), ("Kenai Fjords", 59.92, -149.65), ("Mendenhall Glacier", 58.42, -134.54)),
    "AZ": (("Grand Canyon", 36.10, -112.11), ("Monument Valley", 36.98, -110.10), ("Sedona", 34.87, -111.76)),
    "AR": (("Hot Springs", 34.50, -93.05), ("Buffalo National River", 36.00, -93.20), ("Crystal Bridges", 36.38, -94.21)),
    "CA": (("Yosemite", 37.87, -119.54), ("Golden Gate", 37.82, -122.48), ("Death Valley", 36.53, -116.93)),
    "CO": (("Rocky Mountain National Park", 40.34, -105.68), ("Mesa Verde", 37.18, -108.49), ("Garden of the Gods", 38.87, -104.89)),
    "CT": (("Mystic Seaport", 41.36, -71.97), ("Yale campus", 41.31, -72.93), ("Hammonasset Beach", 41.26, -72.55)),
    "DE": (("Rehoboth Beach", 38.72, -75.08), ("Winterthur", 39.81, -75.60), ("Cape Henlopen", 38.80, -75.09)),
    "FL": (("Everglades", 25.29, -80.90), ("Kennedy Space Center", 28.57, -80.65), ("St. Augustine", 29.90, -81.31)),
    "GA": (("Savannah historic district", 32.08, -81.09), ("Stone Mountain", 33.81, -84.15), ("Okefenokee", 30.74, -82.14)),
    "HI": (("Hawaii Volcanoes", 19.42, -155.29), ("Waikiki", 21.28, -157.83), ("Na Pali Coast", 22.20, -159.58)),
    "ID": (("Craters of the Moon", 43.46, -113.56), ("Sawtooths", 44.15, -114.90), ("Shoshone Falls", 42.60, -114.40)),
    "IL": (("Lincoln Home", 39.80, -89.65), ("Starved Rock", 41.32, -88.99), ("Navy Pier", 41.89, -87.60)),
    "IN": (("Indiana Dunes", 41.65, -87.05), ("Indianapolis Motor Speedway", 39.79, -86.23), ("Brown County", 39.20, -86.23)),
    "IA": (("Effigy Mounds", 43.09, -91.19), ("Amana Colonies", 41.80, -91.87), ("Field of Dreams site", 42.50, -91.06)),
    "KS": (("Tallgrass Prairie", 38.43, -96.56), ("Monument Rocks", 38.79, -100.76), ("Kansas Cosmosphere", 38.06, -97.93)),
    "KY": (("Mammoth Cave", 37.19, -86.10), ("Red River Gorge", 37.83, -83.64), ("Churchill Downs", 38.20, -85.77)),
    "LA": (("French Quarter", 29.96, -90.06), ("Jean Lafitte", 29.78, -90.12), ("Tabasco factory", 29.91, -91.78)),
    "ME": (("Acadia", 44.34, -68.27), ("Portland Head Light", 43.62, -70.21), ("Baxter State Park", 45.90, -68.90)),
    "MD": (("Antietam", 39.47, -77.74), ("Assateague", 38.08, -75.20), ("Inner Harbor", 39.29, -76.61)),
    "MA": (("Freedom Trail", 42.36, -71.06), ("Cape Cod", 41.67, -70.30), ("Walden Pond", 42.44, -71.34)),
    "MI": (("Sleeping Bear Dunes", 44.87, -86.02), ("Mackinac Island", 45.85, -84.62), ("Pictured Rocks", 46.56, -86.32)),
    "MN": (("Boundary Waters", 47.95, -91.50), ("Split Rock Lighthouse", 47.20, -91.37), ("Mall of America", 44.85, -93.24)),
    "MS": (("Vicksburg", 32.35, -90.88), ("Gulf Islands", 30.30, -88.80), ("Natchez Trace", 34.00, -88.50)),
    "MO": (("Gateway Arch", 38.62, -90.18), ("Wilson's Creek", 37.10, -93.41), ("Lake of the Ozarks", 38.20, -92.63)),
    "MT": (("Glacier National Park", 48.76, -113.79), ("Little Bighorn", 45.57, -107.43), ("Yellowstone north", 45.00, -110.70)),
    "NE": (("Chimney Rock", 41.70, -103.35), ("Scott's Bluff", 41.83, -103.70), ("Henry Doorly Zoo", 41.23, -95.93)),
    "NV": (("Las Vegas Strip", 36.11, -115.17), ("Great Basin", 39.00, -114.30), ("Lake Tahoe", 39.10, -120.03)),
    "NH": (("White Mountains", 44.14, -71.36), ("Lake Winnipesaukee", 43.60, -71.30), ("Portsmouth", 43.07, -70.76)),
    "NJ": (("Cape May", 38.94, -74.91), ("Liberty State Park", 40.70, -74.05), ("Pine Barrens", 39.80, -74.60)),
    "NM": (("Carlsbad Caverns", 32.18, -104.44), ("Santa Fe Plaza", 35.69, -105.94), ("White Sands", 32.78, -106.17)),
    "NY": (("Statue of Liberty", 40.69, -74.04), ("Niagara Falls", 43.08, -79.07), ("Adirondacks", 44.10, -73.90)),
    "NC": (("Great Smoky Mountains", 35.61, -83.49), ("Outer Banks", 35.56, -75.47), ("Biltmore", 35.54, -82.55)),
    "ND": (("Theodore Roosevelt National Park", 46.98, -103.45), ("Fort Abraham Lincoln", 46.76, -100.85), ("International Peace Garden", 48.99, -100.05)),
    "OH": (("Cuyahoga Valley", 41.24, -81.55), ("Rock and Roll Hall of Fame", 41.51, -81.70), ("Hocking Hills", 39.43, -82.54)),
    "OK": (("Wichita Mountains", 34.74, -98.64), ("Oklahoma City Memorial", 35.47, -97.52), ("Talimena Drive", 34.70, -94.50)),
    "OR": (("Crater Lake", 42.94, -122.11), ("Cannon Beach", 45.89, -123.96), ("Multnomah Falls", 45.58, -122.12)),
    "PA": (("Independence Hall", 39.95, -75.15), ("Gettysburg", 39.83, -77.23), ("Fallingwater", 39.91, -79.47)),
    "RI": (("Newport mansions", 41.47, -71.30), ("Block Island", 41.17, -71.58), ("WaterFire Providence", 41.82, -71.41)),
    "SC": (("Charleston historic district", 32.78, -79.93), ("Hilton Head", 32.18, -80.74), ("Congaree", 33.79, -80.78)),
    "SD": (("Mount Rushmore", 43.88, -103.46), ("Badlands", 43.86, -102.34), ("Custer State Park", 43.73, -103.42)),
    "TN": (("Great Smoky Mountains", 35.61, -83.51), ("Graceland", 35.05, -90.03), ("Nashville honky-tonks", 36.16, -86.78)),
    "TX": (("Big Bend", 29.25, -103.25), ("The Alamo", 29.43, -98.49), ("Guadalupe Mountains", 31.92, -104.87)),
    "UT": (("Zion", 37.30, -113.03), ("Arches", 38.73, -109.59), ("Temple Square", 40.77, -111.89)),
    "VT": (("Stowe", 44.47, -72.69), ("Burlington waterfront", 44.48, -73.22), ("Bennington Monument", 42.88, -73.20)),
    "VA": (("Shenandoah", 38.29, -78.68), ("Colonial Williamsburg", 37.27, -76.70), ("Arlington Cemetery", 38.88, -77.07)),
    "WA": (("Olympic National Park", 47.80, -123.60), ("Mount Rainier", 46.85, -121.76), ("Pike Place Market", 47.61, -122.34)),
    "WV": (("New River Gorge", 38.07, -81.08), ("Harpers Ferry", 39.32, -77.74), ("Seneca Rocks", 38.83, -79.37)),
    "WI": (("Door County", 45.13, -87.15), ("Apostle Islands", 46.96, -90.66), ("Milwaukee Art Museum", 43.04, -87.90)),
    "WY": (("Yellowstone", 44.43, -110.59), ("Grand Teton", 43.79, -110.68), ("Devils Tower", 44.59, -104.71)),
    "DC": (("National Mall", 38.89, -77.02), ("Smithsonian", 38.89, -77.03), ("Rock Creek Park", 38.96, -77.04)),
}

HISTORY = {
    "MT": "Native nations lived on these plains long before the railroad towns. Little Bighorn is one of the best known battlefields.",
    "WA": "Coast Salish peoples lived around Puget Sound long before the mills. Everett grew as a port and mill town.",
    "ND": "The Mandan, Hidatsa, and Arikara lived along the Missouri long before the territorial capital moved to Bismarck.",
    "ME": "Wabanaki homelands cover this coast. The state line with Canada is part of daily life in towns like Calais.",
    "TX": "Many nations, then Spanish and Mexican settlements, then the republic, all passed through this land before statehood.",
    "NY": "Haudenosaunee homelands, then the Dutch and English port, shaped the state long before the skyline.",
    "CA": "Indigenous nations, Spanish missions, and the Gold Rush all sit under the modern rental market.",
    "AK": "Alaska Native nations have lived here for thousands of years. The state joined the union in 1959.",
    "HI": "The islands were a kingdom before annexation. Native Hawaiian places are not a theme park.",
    "NM": "Pueblo nations, Spanish colonial towns, and the US territorial period all show up in the same plaza.",
}

STATES = {
    "al": "AL", "alabama": "AL", "ak": "AK", "alaska": "AK", "az": "AZ", "arizona": "AZ",
    "ar": "AR", "arkansas": "AR", "ca": "CA", "california": "CA", "co": "CO", "colorado": "CO",
    "ct": "CT", "connecticut": "CT", "de": "DE", "delaware": "DE", "fl": "FL", "florida": "FL",
    "ga": "GA", "georgia": "GA", "hi": "HI", "hawaii": "HI", "id": "ID", "idaho": "ID",
    "il": "IL", "illinois": "IL", "in": "IN", "indiana": "IN", "ia": "IA", "iowa": "IA",
    "ks": "KS", "kansas": "KS", "ky": "KY", "kentucky": "KY", "la": "LA", "louisiana": "LA",
    "me": "ME", "maine": "ME", "md": "MD", "maryland": "MD", "ma": "MA", "massachusetts": "MA",
    "mi": "MI", "michigan": "MI", "mn": "MN", "minnesota": "MN", "ms": "MS", "mississippi": "MS",
    "mo": "MO", "missouri": "MO", "mt": "MT", "montana": "MT", "ne": "NE", "nebraska": "NE",
    "nv": "NV", "nevada": "NV", "nh": "NH", "new hampshire": "NH", "nj": "NJ", "new jersey": "NJ",
    "nm": "NM", "new mexico": "NM", "ny": "NY", "new york": "NY", "nc": "NC", "north carolina": "NC",
    "nd": "ND", "north dakota": "ND", "oh": "OH", "ohio": "OH", "ok": "OK", "oklahoma": "OK",
    "or": "OR", "oregon": "OR", "pa": "PA", "pennsylvania": "PA", "ri": "RI", "rhode island": "RI",
    "sc": "SC", "south carolina": "SC", "sd": "SD", "south dakota": "SD", "tn": "TN", "tennessee": "TN",
    "tx": "TX", "texas": "TX", "ut": "UT", "utah": "UT", "vt": "VT", "vermont": "VT",
    "va": "VA", "virginia": "VA", "wa": "WA", "washington": "WA", "wv": "WV", "west virginia": "WV",
    "wi": "WI", "wisconsin": "WI", "wy": "WY", "wyoming": "WY", "dc": "DC",
}


def parse_place(text: str) -> tuple[str, str] | None:
    raw = " ".join(text.replace(".", " ").split())
    if not raw:
        return None
    if "," in raw:
        city, rest = raw.split(",", 1)
        state = _state_token(rest)
        if state and city.strip():
            return _city_name(city), state
    parts = raw.split()
    if len(parts) >= 3:
        tail = " ".join(parts[-2:]).lower()
        if tail in STATES:
            return _city_name(" ".join(parts[:-2])), STATES[tail]
    if len(parts) >= 2:
        state = _state_token(parts[-1])
        if state:
            return _city_name(" ".join(parts[:-1])), state
    return None


def _state_token(text: str) -> str | None:
    return STATES.get(" ".join(text.lower().split()))


def _city_name(text: str) -> str:
    small = {"of", "the"}
    words = []
    for word in text.split():
        words.append(word.lower() if word.lower() in small else word[:1].upper() + word[1:].lower())
    return " ".join(words)


def locate(city: str, state: str) -> tuple[float, float, str]:
    pin = unit_pin(city, state)
    if pin:
        return pin[0], pin[1], "a Harbor and Pine listing in that city"
    capital = CAPITALS.get(state)
    if capital:
        return capital[1], capital[2], f"the state capital {capital[0]}, because that town is not in the catalog"
    return 39.8, -98.6, "the middle of the country"


def weather_line(lat: float, lon: float) -> str:
    if os.getenv("NIGHTDESK_SKIP_LIVE") == "1":
        return "Live weather is off for this run."
    try:
        response = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m",
                "temperature_unit": "fahrenheit",
                "timezone": "auto",
            },
            timeout=3.0,
        )
        response.raise_for_status()
        current = response.json()["current"]
        return f"About {float(current['temperature_2m']):.0f} F right now."
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return "The weather service did not answer."


def _search(query: str) -> str:
    url = "https://duckduckgo.com/?q=" + quote_plus(query)
    remember_source(url, query[:80], "search")
    return url


def portals(city: str, state: str) -> list[tuple[str, str]]:
    slug = quote_plus(f"{city} {state}")
    city_slug = quote_plus(city)
    state_slug = quote_plus(state)
    pairs = [
        ("Apartments.com", f"https://www.apartments.com/search/?query={slug}"),
        ("Zillow", f"https://www.zillow.com/homes/for_rent/{city_slug}-{state_slug}_rb/"),
        ("Realtor", f"https://www.realtor.com/apartments/{city_slug}_{state_slug}"),
        ("Rent.com", f"https://www.rent.com/search?query={slug}"),
        ("Zumper", f"https://www.zumper.com/apartments-for-rent/{city_slug}-{state_slug}"),
        ("HotPads", f"https://hotpads.com/search?query={slug}"),
        ("Apartment List", f"https://www.apartmentlist.com/search?query={slug}"),
        ("Craigslist", f"https://www.craigslist.org/search/apa?query={slug}"),
        ("Redfin", f"https://www.redfin.com/rentals/{city_slug}-{state_slug}"),
        ("Homes.com", f"https://www.homes.com/apartments-for-rent/{city_slug}-{state_slug}/"),
    ]
    for title, url in pairs:
        remember_source(url, f"{title} {city}", "portal")
    return pairs


def area_brief(city: str, state: str, lat: float, lon: float, rural: bool) -> str:
    ensure()
    history = HISTORY.get(state) or (
        "People lived here long before the rental listings. The state historical society is the right next stop."
    )
    neighborhood = "This reads as a rural search." if rural else "This reads as a town or city search."
    visits = VISITS.get(state) or (
        (CAPITALS.get(state, ("the capitol", lat, lon))[0] + " capitol", lat, lon),
        ("A national park nearby", lat, lon),
        ("The state history museum", lat, lon),
    )
    visit_lines = []
    for name, vlat, vlon in visits[:3]:
        away = miles(lat, lon, vlat, vlon)
        visit_lines.append(f"{name}, about {away:.0f} miles from {city}")
    food = (
        f"Vegetarian search: {_search('vegetarian restaurant ' + city + ' ' + state)}\n"
        f"Other restaurants: {_search('best restaurants ' + city + ' ' + state)}\n"
        f"Indian food search: {_search('Indian restaurant ' + city + ' ' + state)}\n"
        f"Bar search: {_search('bar ' + city + ' ' + state)}"
    )
    school = (
        f"Schools: use NCES for {city}, {state}. I will not invent a rating. "
        "https://nces.ed.gov/ccd/schoolsearch/"
    )
    remember_source("https://nces.ed.gov/ccd/schoolsearch/", "NCES school search", "schools")
    return (
        f"{city}, {state}. {neighborhood} {weather_line(lat, lon)}\n"
        f"History: {history}\n"
        f"{school}\n"
        "I do not rank restaurants. These are searches, not ads:\n"
        f"{food}\n"
        "Three well known visits in the state:\n"
        + "\n".join(f"- {line}" for line in visit_lines)
    )