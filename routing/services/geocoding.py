"""Turn a user's start/finish text into coordinates.

Order of attempts, cheapest first:
1. "lat,lon"              -> parsed directly, no API call
2. "City, ST" / "City, State" -> looked up in the local cities table, no API call
3. anything else          -> one call to the free Nominatim geocoder (cached)
"""

import re
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from routing.models import City

from .errors import InvalidLocation, UpstreamError
from .text import city_key

STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI",
    "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND",
    "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN",
    "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
STATE_CODES = set(STATE_NAMES.values())

# Contiguous USA. Alaska and Hawaii are excluded: a road trip from the lower 48
# to either needs Canada or a ferry, which is outside the brief.
US_BOUNDS = {"min_lat": 24.3, "max_lat": 49.5, "min_lon": -125.0, "max_lon": -66.8}

_LATLON_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


@dataclass
class Location:
    query: str
    label: str
    lat: float
    lon: float
    source: str  # "coordinates" | "local_cities" | "nominatim"

    def as_dict(self):
        return {"query": self.query, "label": self.label, "lat": round(self.lat, 6),
                "lon": round(self.lon, 6), "geocoded_by": self.source}


def _check_in_usa(loc: Location) -> Location:
    b = US_BOUNDS
    if not (b["min_lat"] <= loc.lat <= b["max_lat"] and b["min_lon"] <= loc.lon <= b["max_lon"]):
        raise InvalidLocation(
            f"'{loc.query}' resolves to ({loc.lat:.4f}, {loc.lon:.4f}), which is outside "
            "the contiguous USA."
        )
    return loc


def _local_city(text: str):
    if "," not in text:
        return None
    city_part, state_part = (p.strip() for p in text.rsplit(",", 1))
    state_part = re.sub(r"\s+\d{5}(-\d{4})?$", "", state_part)  # drop a ZIP
    state_part = re.sub(r"\s*,?\s*(usa|us|united states)$", "", state_part, flags=re.I)
    state = state_part.upper() if state_part.upper() in STATE_CODES else STATE_NAMES.get(
        state_part.lower())
    if not state:
        return None
    city = City.objects.filter(name_key=city_key(city_part), state=state).first()
    if city is None:
        return None
    return Location(text, f"{city.name}, {city.state}", city.latitude, city.longitude,
                    "local_cities")


def _nominatim(text: str, counter):
    cache_key = f"geocode:{text.lower()}"
    hit = cache.get(cache_key)
    if hit:
        return Location(text, hit["label"], hit["lat"], hit["lon"], "nominatim")

    cfg = settings.FUEL_ROUTE
    counter["external_api_calls"] += 1
    try:
        resp = requests.get(
            cfg["NOMINATIM_URL"],
            params={"q": text, "format": "jsonv2", "countrycodes": "us", "limit": 1},
            headers={"User-Agent": cfg["HTTP_USER_AGENT"]},
            timeout=cfg["HTTP_TIMEOUT_SECONDS"],
        )
        resp.raise_for_status()
        results = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise UpstreamError(f"Geocoding '{text}' failed: {exc}") from exc
    if not results:
        raise InvalidLocation(f"Could not find a US location for '{text}'.")
    top = results[0]
    data = {"label": top.get("display_name", text), "lat": float(top["lat"]),
            "lon": float(top["lon"])}
    cache.set(cache_key, data)
    return Location(text, data["label"], data["lat"], data["lon"], "nominatim")


def geocode(text: str, counter) -> Location:
    text = (text or "").strip()
    if not text:
        raise InvalidLocation("Both 'start' and 'finish' are required.")

    m = _LATLON_RE.match(text)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        return _check_in_usa(Location(text, f"{lat}, {lon}", lat, lon, "coordinates"))

    loc = _local_city(text) or _nominatim(text, counter)
    return _check_in_usa(loc)
