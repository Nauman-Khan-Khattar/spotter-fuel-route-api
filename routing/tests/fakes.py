"""A stand-in for the OSRM API so tests run offline and count calls."""

from unittest import mock

from routing.services.geo import densify

# Rough I-80/I-76/I-70 corridor, New York -> San Francisco.
COAST_TO_COAST = [
    (40.7128, -74.0060), (40.2732, -76.8867), (40.4406, -79.9959), (39.9612, -82.9988),
    (39.7684, -86.1581), (38.6270, -90.1994), (39.0997, -94.5786), (39.0473, -95.6752),
    (38.8403, -97.6114), (39.3500, -101.7101), (39.7392, -104.9903), (41.1400, -104.8202),
    (41.3114, -105.5911), (41.5875, -109.2029), (40.7608, -111.8910), (40.8324, -115.7631),
    (39.5296, -119.8138), (38.5816, -121.4944), (37.7749, -122.4194),
]


class FakeOSRM:
    def __init__(self, waypoints=COAST_TO_COAST, detour=1.08):
        self.waypoints = waypoints
        self.detour = detour
        self.calls = 0

    def response(self):
        lat = [p[0] for p in self.waypoints]
        lon = [p[1] for p in self.waypoints]
        d_lat, d_lon, cum = densify(lat, lon, max_step_miles=5)
        miles = cum[-1] * self.detour
        return {
            "code": "Ok",
            "routes": [{
                "distance": miles * 1609.344,
                "duration": miles / 60 * 3600,
                "geometry": {"type": "LineString",
                             "coordinates": [[float(x), float(y)] for x, y in zip(d_lon, d_lat)]},
            }],
        }

    def get(self, url, params=None, headers=None, timeout=None):
        assert "/route/v1/driving/" in url, url
        self.calls += 1
        resp = mock.Mock(status_code=200)
        resp.json.return_value = self.response()
        return resp

    def patch(self):
        return mock.patch("routing.services.routing_client.requests.get", side_effect=self.get)
