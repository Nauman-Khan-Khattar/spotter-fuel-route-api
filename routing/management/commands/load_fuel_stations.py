"""Load US city centroids and the fuel price CSV into the database.

The fuel CSV has no coordinates, so each station is placed at its city's
centroid. Doing this once, offline, means a route request never has to
geocode stations at request time.
"""

import csv
from decimal import Decimal

import requests
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from routing.models import City, FuelStation
from routing.services.text import city_key

# Places in the fuel file that the cities list spells differently or omits.
CITY_OVERRIDES = {
    ("port wentworth", "GA"): (32.1488, -81.1632),
    ("university park", "IL"): (41.4436, -87.6839),
    ("evergreen", "AL"): (31.4335, -86.9569),
    ("henrico", "VA"): (37.5059, -77.3328),
    ("elizabethport", "NJ"): (40.6487, -74.1849),
    ("brookpark", "OH"): (41.3984, -81.8046),
}

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL",
    "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE",
    "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD",
    "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
}


class Command(BaseCommand):
    help = "Load city centroids and fuel stations (with coordinates) into the database."

    def add_arguments(self, parser):
        parser.add_argument("--fuel-csv", default=str(settings.FUEL_ROUTE["FUEL_CSV"]))
        parser.add_argument("--cities-csv", default=str(settings.FUEL_ROUTE["CITIES_CSV"]))

    def handle(self, *args, **opts):
        cities_path = opts["cities_csv"]
        self._ensure_cities_file(cities_path)

        with transaction.atomic():
            City.objects.all().delete()
            FuelStation.objects.all().delete()
            coords = self._load_cities(cities_path)
            self._load_stations(opts["fuel_csv"], coords)

    def _ensure_cities_file(self, path):
        from pathlib import Path

        p = Path(path)
        if p.exists():
            return
        url = settings.FUEL_ROUTE["CITIES_CSV_URL"]
        self.stdout.write(f"Downloading US city centroids from {url} ...")
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(resp.content)

    def _load_cities(self, path):
        coords = {}
        objs = []
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                key = (city_key(row["CITY"]), row["STATE_CODE"].strip())
                if key in coords:
                    continue
                lat, lon = float(row["LATITUDE"]), float(row["LONGITUDE"])
                coords[key] = (lat, lon)
                objs.append(City(name=row["CITY"].strip(), name_key=key[0], state=key[1],
                                 latitude=lat, longitude=lon))
        for (name, state), (lat, lon) in CITY_OVERRIDES.items():
            key = (city_key(name), state)
            if key not in coords:
                coords[key] = (lat, lon)
                objs.append(City(name=name.title(), name_key=key[0], state=state,
                                 latitude=lat, longitude=lon))
        City.objects.bulk_create(objs, batch_size=2000)
        self.stdout.write(f"Loaded {len(objs)} cities.")
        return coords

    def _load_stations(self, path, coords):
        best = {}  # (opis_id, address) -> row with the lowest price
        skipped_non_us = skipped_unknown = 0
        with open(path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                state = row["State"].strip()
                if state not in US_STATES:
                    skipped_non_us += 1
                    continue
                key = (city_key(row["City"]), state)
                if key not in coords:
                    skipped_unknown += 1
                    continue
                price = Decimal(row["Retail Price"].strip())
                dedupe = (int(row["OPIS Truckstop ID"]), row["Address"].strip().upper())
                if dedupe in best and best[dedupe][0] <= price:
                    continue
                best[dedupe] = (price, row, coords[key])

        objs = []
        for (opis_id, _), (price, row, (lat, lon)) in best.items():
            rack = row.get("Rack ID", "").strip()
            objs.append(FuelStation(
                opis_id=opis_id,
                name=row["Truckstop Name"].strip(),
                address=row["Address"].strip(),
                city=row["City"].strip(),
                state=row["State"].strip(),
                rack_id=int(rack) if rack.isdigit() else None,
                retail_price=price,
                latitude=lat,
                longitude=lon,
            ))
        FuelStation.objects.bulk_create(objs, batch_size=2000)
        self.stdout.write(self.style.SUCCESS(
            f"Loaded {len(objs)} US fuel stations "
            f"(skipped {skipped_non_us} non-US rows, {skipped_unknown} with unknown city)."
        ))
