# Fuel Route Planner API (Django)

Give it a start and a finish anywhere in the USA. It returns the driving route on
a map, where to fuel up along the way, how much to buy at each stop, and the total
fuel bill, using the prices in `data/fuel-prices-for-be-assessment.csv`.

* Vehicle: **500-mile range**, **10 mpg** (50-gallon tank).
* **One call** to the free routing API per request (OSRM). Zero calls when the
  route is cached. Station lookup and optimisation happen in memory in ~15-40 ms.
* Built with **Django 6.1** (latest stable), numpy and scipy. No paid APIs, no keys.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate     # Python 3.12+
pip install -r requirements.txt
python manage.py migrate
python manage.py load_fuel_stations   # one-off: geocodes all stations (~3 s)
python manage.py runserver
```

Then open:

* JSON: <http://127.0.0.1:8000/api/route/?start=New%20York,%20NY&finish=San%20Francisco,%20CA>
* Map: <http://127.0.0.1:8000/api/route/map/?start=New%20York,%20NY&finish=San%20Francisco,%20CA>

A Postman collection is in `postman/fuel-route.postman_collection.json`.

Run the tests (they mock the routing API, so they work offline):

```bash
python manage.py test
```

## API

### `GET /api/route/` or `POST /api/route/`

| Parameter        | Required | Default | Meaning |
|------------------|----------|---------|---------|
| `start`          | yes      |         | `"City, ST"`, `"City, State"`, `"lat,lon"` or any US address |
| `finish`         | yes      |         | same |
| `start_fuel`     | no       | `1.0`   | Tank level at the start, 0 to 1. `0` means "just enough to reach the first station". |
| `stop_penalty`   | no       | `10`    | Dollars a fuel stop "costs" in time. `0` gives the pure cheapest fuel bill (often with many tiny top-ups). |
| `corridor_miles` | no       | `10`    | How far from the route a station may be. |

GET takes query parameters; POST takes the same keys as JSON:

```bash
curl -X POST http://127.0.0.1:8000/api/route/ \
  -H 'Content-Type: application/json' \
  -d '{"start": "Chicago, IL", "finish": "Houston, TX"}'
```

Response (abridged, example values):

```jsonc
{
  "start":  {"query": "New York, NY", "label": "New York, NY", "lat": 40.74838, "lon": -73.996705, "geocoded_by": "local_cities"},
  "finish": {"query": "San Francisco, CA", "label": "San Francisco, CA", "lat": 37.775, "lon": -122.4183, "geocoded_by": "local_cities"},
  "route":  {"distance_miles": 3001.4, "duration_hours": 50.02},
  "fuel_stops": [
    {
      "stop_number": 1,
      "opis_id": 72783, "name": "SHEETZ #770", "address": "I-70 & US-42", "city": "London", "state": "OH",
      "price_per_gallon": 2.999,
      "mile_marker": 544.4,                 // where along the route
      "distance_from_route_miles": 2.3,
      "fuel_on_arrival_gallons": 0.0,
      "gallons_purchased": 41.22,
      "cost": 123.61,
      "lat": 39.90007, "lon": -83.4439
    }
    // ...
  ],
  "summary": {
    "total_fuel_cost": 767.84,              // money spent on fuel along the way
    "total_gallons_purchased": 250.14,
    "number_of_stops": 7,
    "trip_fuel_needed_gallons": 300.14,
    "start_fuel_gallons": 50.0,
    "average_price_paid": 3.07,
    "stations_considered": 349
  },
  "assumptions": {"max_range_miles": 500, "mpg": 10, "start_fuel_fraction": 1.0, "corridor_miles": 10, "stop_penalty_dollars": 10, "arrive_with_empty_tank": true},
  "map": { "type": "FeatureCollection", "features": [ /* route LineString, start, finish, each fuel stop */ ] },
  "map_url": "http://127.0.0.1:8000/api/route/map/?start=...",
  "meta": {"external_api_calls": 1, "optimise_ms": 14.0, "elapsed_ms": 812.5, "cached": false}  // elapsed is mostly the OSRM call
}
```

The `map` field is GeoJSON, so it drops straight into Leaflet, Mapbox or
<https://geojson.io>. `map_url` opens the same result drawn on a Leaflet map with
the stops listed beside it; it reuses the cached plan, so it makes no extra API calls.

Errors come back as `{"error": "..."}`: `400` for bad input or a location outside
the contiguous USA, `422` when no plan is possible (a stretch with no station
within the vehicle's range), `502` if the routing service fails.

### `GET /api/health/`

Returns how many stations are loaded.

## How it works

```
request -> geocode start/finish -> 1 OSRM call -> stations near route -> optimiser -> JSON + map
            (local, usually)        (cached)       (KD-tree, in memory)   (DP + greedy)
```

1. **Stations are geocoded once, offline.** The CSV has no coordinates, so
   `load_fuel_stations` places each station at its city's centroid (US Cities
   Database) and stores it in the DB. Duplicate rows for the same truck stop keep
   the lowest price. Canadian rows are skipped (the brief is US-only), leaving
   6,626 US stations.
2. **Start and finish** are parsed as `lat,lon`, or looked up in the same local
   city table (`"Dallas, TX"`). Only free-form addresses hit the free Nominatim
   geocoder. So a normal request makes **exactly one** external call; the worst
   case is three.
3. **One routing call** to the public OSRM server returns the full road geometry,
   distance and duration. Results are cached.
4. **Stations along the route.** All stations sit in memory as numpy arrays. The
   route is densified to 1-mile steps and put in a KD-tree (scipy) on the unit
   sphere; every station in the route's bounding box gets its distance from the
   road and its mile marker in one vectorised query.
5. **Optimiser** (`routing/services/optimizer.py`):
   * The core is the classic greedy for refuelling on a fixed route, which is
     provably cost-optimal: look one tank ahead; if a cheaper station is in reach,
     buy just enough to get there, otherwise fill up. The destination counts as a
     free station, so the truck arrives empty.
   * Pure cost-optimal plans make silly tiny top-ups (17 stops coast to coast to
     save under $5). So a dynamic program over (station, miles of fuel in tank)
     first picks *which* stations to use, charging `stop_penalty` per stop; the
     greedy then sets the exact gallons. Each station is one numpy step, so this
     takes milliseconds. With `stop_penalty=0` you get the exact optimum.
   * Tests check the greedy against a linear-programming solver on 200 random
     routes, and check that penalised plans never run dry or overfill.

### Project layout

```
config/                     Django settings and root URLs
routing/
  models.py                 City, FuelStation
  management/commands/
    load_fuel_stations.py   CSV -> DB with coordinates (run once)
  services/
    geocoding.py            lat,lon | local city table | Nominatim
    routing_client.py       single OSRM call, cached
    station_index.py        in-memory KD-tree search along the route
    optimizer.py            greedy + stop-penalty DP
    planner.py              ties it together, builds the response
  views.py, urls.py         /api/route/, /api/route/map/, /api/health/
  templates/routing/map.html  Leaflet map
  tests/                    optimiser, API and real-data tests (routing mocked)
data/                       fuel price CSV (US cities CSV is downloaded on load)
postman/                    Postman collection
```

## Assumptions and limits

* Station positions are city centroids, so `distance_from_route_miles` is
  approximate and the small detour to a station isn't added to the distance.
* The vehicle starts with a full tank by default and `total_fuel_cost` is the
  money spent at stops. Set `start_fuel=0` to price nearly the whole trip.
* Alaska and Hawaii are rejected (no road route from the lower 48 without
  Canada or a ferry).
* The public OSRM demo server is fine for a demo but rate-limited. For production,
  point `OSRM_BASE_URL` at a self-hosted OSRM or another provider, and swap the
  local-memory cache for Redis.

Settings can be overridden with env vars: `MAX_RANGE_MILES`, `MPG`,
`CORRIDOR_MILES`, `STOP_PENALTY`, `OSRM_BASE_URL`, `NOMINATIM_URL`,
`DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`.

## Data credits

* Fuel prices: provided with the assessment.
* City centroids: [US Cities Database](https://github.com/kelvins/US-Cities-Database).
* Routing: [OSRM](https://project-osrm.org/), map tiles and geocoding: OpenStreetMap.
