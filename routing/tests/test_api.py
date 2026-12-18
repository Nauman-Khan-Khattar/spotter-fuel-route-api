import json
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from unittest import skipUnless

from routing.models import City, FuelStation
from routing.services.station_index import reset_index

from .fakes import COAST_TO_COAST, FakeOSRM

HAS_CITY_DATA = Path(settings.FUEL_ROUTE["CITIES_CSV"]).exists()


class BaseAPITest(TestCase):
    def setUp(self):
        cache.clear()
        reset_index()
        self.osrm = FakeOSRM()
        p = self.osrm.patch()
        p.start()
        self.addCleanup(p.stop)

    def get(self, **params):
        return self.client.get("/api/route/", params)


class SmallDatasetTests(BaseAPITest):
    """Hand-made stations along the fake route, so the expected answer is known."""

    @classmethod
    def setUpTestData(cls):
        for name, st, lat, lon in [("New York", "NY", 40.7128, -74.0060),
                                   ("San Francisco", "CA", 37.7749, -122.4194)]:
            City.objects.create(name=name, name_key=name.lower(), state=st,
                                latitude=lat, longitude=lon)
        # Pairs at the same towns: the cheaper one of each pair should be chosen.
        towns = COAST_TO_COAST[1:-1]
        for i, (lat, lon) in enumerate(towns):
            for j, price in enumerate(("3.50", "3.10")):
                FuelStation.objects.create(
                    opis_id=i * 10 + j, name=f"Stop {i}-{j}", address="I-80", city=f"T{i}",
                    state="XX", retail_price=Decimal(price), latitude=lat, longitude=lon)
        # A cheap station far away from the route must be ignored.
        FuelStation.objects.create(opis_id=999, name="Far away", address="x", city="Miami",
                                   state="FL", retail_price=Decimal("1.00"),
                                   latitude=25.76, longitude=-80.19)

    def test_plan_uses_one_routing_call_and_cheapest_stations(self):
        r = self.get(start="New York, NY", finish="San Francisco, CA")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertEqual(self.osrm.calls, 1)
        self.assertEqual(body["meta"]["external_api_calls"], 1)
        self.assertGreater(body["summary"]["number_of_stops"], 3)
        self.assertTrue(all(s["price_per_gallon"] == 3.10 for s in body["fuel_stops"]))
        self.assertNotIn("Far away", [s["name"] for s in body["fuel_stops"]])

        # Fuel bought + starting tank covers the trip exactly.
        s = body["summary"]
        self.assertAlmostEqual(s["total_gallons_purchased"] + s["start_fuel_gallons"],
                               s["trip_fuel_needed_gallons"], delta=0.05)
        self.assertAlmostEqual(s["total_fuel_cost"], s["total_gallons_purchased"] * 3.10,
                               delta=0.05)
        # Never more than 500 miles between fuel-ups.
        miles = [0] + [x["mile_marker"] for x in body["fuel_stops"]] + [
            body["route"]["distance_miles"]]
        self.assertTrue(all(b - a <= 500 for a, b in zip(miles, miles[1:])))

        kinds = [f["properties"]["kind"] for f in body["map"]["features"]]
        self.assertEqual(kinds[:3], ["route", "start", "finish"])
        self.assertIn("/api/route/map/?", body["map_url"])

    def test_second_request_is_served_from_cache(self):
        self.get(start="New York, NY", finish="San Francisco, CA")
        r = self.get(start="New York, NY", finish="San Francisco, CA")
        self.assertTrue(r.json()["meta"]["cached"])
        self.assertEqual(self.osrm.calls, 1)

    def test_post_json_and_coordinates(self):
        r = self.client.post("/api/route/", json.dumps(
            {"start": "40.7128,-74.0060", "finish": "37.7749,-122.4194", "start_fuel": 0.5}),
            content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["start"]["geocoded_by"], "coordinates")
        self.assertEqual(r.json()["summary"]["start_fuel_gallons"], 25)

    def test_map_page_renders_without_new_api_calls(self):
        self.get(start="New York, NY", finish="San Francisco, CA")
        r = self.client.get("/api/route/map/", {"start": "New York, NY",
                                                 "finish": "San Francisco, CA"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "leaflet")
        self.assertEqual(self.osrm.calls, 1)

    def test_validation_errors(self):
        self.assertEqual(self.get(start="New York, NY").status_code, 400)
        r = self.get(start="51.5,-0.12", finish="New York, NY")
        self.assertEqual(r.status_code, 400)
        self.assertIn("outside", r.json()["error"])
        self.assertEqual(self.get(start="New York, NY", finish="San Francisco, CA",
                                  start_fuel="2").status_code, 400)
        r = self.client.post("/api/route/", "not json", content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_gap_longer_than_range_returns_422(self):
        FuelStation.objects.all().delete()
        reset_index()
        r = self.get(start="New York, NY", finish="San Francisco, CA")
        self.assertEqual(r.status_code, 422)


@skipUnless(HAS_CITY_DATA, "run `python manage.py load_fuel_stations` first to fetch city data")
class RealDatasetTests(BaseAPITest):
    """The real fuel price file on the fake coast-to-coast route."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_fuel_stations", verbosity=0, stdout=open("/dev/null", "w"))

    def test_coast_to_coast(self):
        r = self.get(start="New York, NY", finish="San Francisco, CA")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertEqual(body["meta"]["external_api_calls"], 1)
        self.assertGreaterEqual(body["summary"]["number_of_stops"], 5)
        miles = [0] + [x["mile_marker"] for x in body["fuel_stops"]] + [
            body["route"]["distance_miles"]]
        self.assertTrue(all(b - a <= 500 for a, b in zip(miles, miles[1:])))
        self.assertLess(body["meta"]["elapsed_ms"], 1000)
