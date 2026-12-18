"""Driving route from the free public OSRM API: exactly one HTTP call per route."""

from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from .errors import NoFeasiblePlan, UpstreamError

METERS_PER_MILE = 1609.344


@dataclass
class Route:
    coordinates: list  # [[lon, lat], ...] as GeoJSON
    distance_miles: float
    duration_hours: float


def get_route(start, finish, counter) -> Route:
    """start/finish are objects with .lat and .lon."""
    coords = f"{start.lon:.5f},{start.lat:.5f};{finish.lon:.5f},{finish.lat:.5f}"
    cache_key = f"osrm:{coords}"
    hit = cache.get(cache_key)
    if hit:
        return Route(**hit)

    cfg = settings.FUEL_ROUTE
    url = f"{cfg['OSRM_BASE_URL'].rstrip('/')}/route/v1/driving/{coords}"
    counter["external_api_calls"] += 1
    try:
        resp = requests.get(
            url,
            params={"overview": "full", "geometries": "geojson", "steps": "false",
                    "alternatives": "false"},
            headers={"User-Agent": cfg["HTTP_USER_AGENT"]},
            timeout=cfg["HTTP_TIMEOUT_SECONDS"],
        )
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise UpstreamError(f"Routing request failed: {exc}") from exc

    if data.get("code") != "Ok" or not data.get("routes"):
        msg = data.get("message") or data.get("code") or f"HTTP {resp.status_code}"
        if data.get("code") in {"NoRoute", "NoSegment"}:
            raise NoFeasiblePlan(f"No driving route found: {msg}")
        raise UpstreamError(f"Routing service error: {msg}")

    r = data["routes"][0]
    route = Route(
        coordinates=r["geometry"]["coordinates"],
        distance_miles=r["distance"] / METERS_PER_MILE,
        duration_hours=r["duration"] / 3600,
    )
    cache.set(cache_key, route.__dict__)
    return route
