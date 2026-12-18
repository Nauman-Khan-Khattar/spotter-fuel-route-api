"""Ties the pieces together: geocode -> route (1 API call) -> stations -> optimise."""

import hashlib
import json
import time
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache

from routing.models import FuelStation

from .errors import InvalidLocation
from .geo import thin_line
from .geocoding import geocode
from .optimizer import plan_fuel_stops
from .routing_client import get_route
from .station_index import get_index


def _float_param(value, name, default, lo, hi):
    if value in (None, ""):
        return default
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise InvalidLocation(f"'{name}' must be a number.")
    if not lo <= v <= hi:
        raise InvalidLocation(f"'{name}' must be between {lo} and {hi}.")
    return v


def plan_trip(start_text, finish_text, start_fuel=None, corridor_miles=None,
              stop_penalty=None):
    cfg = settings.FUEL_ROUTE
    max_range, mpg = cfg["MAX_RANGE_MILES"], cfg["MPG"]
    start_fuel = _float_param(start_fuel, "start_fuel", 1.0, 0.0, 1.0)
    corridor = _float_param(corridor_miles, "corridor_miles", cfg["CORRIDOR_MILES"], 0.5, 50)
    stop_penalty = _float_param(stop_penalty, "stop_penalty", cfg["STOP_PENALTY"], 0, 1000)

    key_src = json.dumps([start_text.strip().lower(), finish_text.strip().lower(),
                          start_fuel, corridor, stop_penalty, max_range, mpg])
    cache_key = "plan:" + hashlib.sha256(key_src.encode()).hexdigest()
    started = time.perf_counter()
    hit = cache.get(cache_key)
    if hit:
        hit = json.loads(hit)
        hit["meta"].update(cached=True, external_api_calls=0,
                           elapsed_ms=round((time.perf_counter() - started) * 1000, 1))
        return hit

    counter = {"external_api_calls": 0}
    start = geocode(start_text, counter)
    finish = geocode(finish_text, counter)
    route = get_route(start, finish, counter)
    t_route = time.perf_counter()

    candidates = get_index().along_route(route.coordinates, route.distance_miles, corridor)
    # With an empty tank, assume just enough fuel to reach the first station.
    start_fuel_miles = start_fuel * max_range
    if start_fuel == 0 and candidates:
        start_fuel_miles = min(candidates[0].mile, max_range)
    plan = plan_fuel_stops(candidates, route.distance_miles, max_range, mpg, start_fuel_miles,
                           stop_penalty=stop_penalty)

    stations = FuelStation.objects.in_bulk([p.candidate.station_id for p in plan.purchases])
    stops = []
    features = [{
        "type": "Feature",
        "properties": {"kind": "route", "distance_miles": round(route.distance_miles, 1)},
        "geometry": {"type": "LineString",
                     "coordinates": [[round(x, 5), round(y, 5)]
                                     for x, y in thin_line(route.coordinates)]},
    }]
    for kind, loc in (("start", start), ("finish", finish)):
        features.append({"type": "Feature",
                         "properties": {"kind": kind, "label": loc.label},
                         "geometry": {"type": "Point", "coordinates": [loc.lon, loc.lat]}})

    for n, p in enumerate(plan.purchases, 1):
        s = stations[p.candidate.station_id]
        stop = {
            "stop_number": n,
            "opis_id": s.opis_id,
            "name": s.name,
            "address": s.address,
            "city": s.city,
            "state": s.state,
            "price_per_gallon": round(float(s.retail_price), 3),
            "mile_marker": round(p.candidate.mile, 1),
            "distance_from_route_miles": round(p.candidate.off_route_miles, 1),
            "fuel_on_arrival_gallons": round(p.fuel_on_arrival_miles / mpg, 2),
            "gallons_purchased": round(p.gallons, 2),
            "cost": round(p.cost, 2),
            "lat": round(s.latitude, 5),
            "lon": round(s.longitude, 5),
        }
        stops.append(stop)
        features.append({"type": "Feature", "properties": {"kind": "fuel_stop", **stop},
                         "geometry": {"type": "Point",
                                      "coordinates": [stop["lon"], stop["lat"]]}})

    trip_gallons = route.distance_miles / mpg
    result = {
        "start": start.as_dict(),
        "finish": finish.as_dict(),
        "route": {
            "distance_miles": round(route.distance_miles, 1),
            "duration_hours": round(route.duration_hours, 2),
        },
        "fuel_stops": stops,
        "summary": {
            "total_fuel_cost": round(plan.total_cost, 2),
            "total_gallons_purchased": round(plan.total_gallons, 2),
            "number_of_stops": len(stops),
            "trip_fuel_needed_gallons": round(trip_gallons, 2),
            "start_fuel_gallons": round(plan.start_fuel_miles / mpg, 2),
            "average_price_paid": round(plan.total_cost / plan.total_gallons, 3)
            if plan.total_gallons else None,
            "stations_considered": len(candidates),
        },
        "assumptions": {
            "max_range_miles": max_range,
            "mpg": mpg,
            "start_fuel_fraction": start_fuel,
            "corridor_miles": corridor,
            "stop_penalty_dollars": stop_penalty,
            "arrive_with_empty_tank": True,
        },
        "map": {"type": "FeatureCollection", "features": features},
        "meta": {
            "external_api_calls": counter["external_api_calls"],
            "routing_provider": f"OSRM ({urlparse(cfg['OSRM_BASE_URL']).netloc})",
            "optimise_ms": round((time.perf_counter() - t_route) * 1000, 1),
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "cached": False,
        },
    }
    cache.set(cache_key, json.dumps(result))
    return result
