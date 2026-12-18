"""In-memory spatial index of fuel stations.

Stations are read from the database once per process and kept as numpy
arrays. For each request we build a KD-tree over the (densified) route and
ask, for every station inside the route's bounding box, how far it is from
the route and at which mile it meets it. That is a few milliseconds even for
a coast-to-coast trip.
"""

import threading
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from routing.models import FuelStation

from .geo import chord_to_miles, densify, to_unit_vectors

_lock = threading.Lock()
_index = None


@dataclass
class Candidate:
    station_id: int
    mile: float              # distance along the route where the station meets it
    off_route_miles: float   # straight-line distance from the route
    price: float


class StationIndex:
    def __init__(self, rows):
        self.ids = np.array([r[0] for r in rows], dtype=np.int64)
        self.lat = np.array([r[1] for r in rows], dtype=float)
        self.lon = np.array([r[2] for r in rows], dtype=float)
        self.price = np.array([float(r[3]) for r in rows], dtype=float)

    def __len__(self):
        return len(self.ids)

    def along_route(self, coordinates, route_miles, corridor_miles):
        """Stations within corridor_miles of the route, sorted by mile marker."""
        if not len(self):
            return []
        line = np.asarray(coordinates, dtype=float)
        r_lat, r_lon, cum = densify(line[:, 1], line[:, 0], max_step_miles=1.0)
        # Scale our haversine length to the router's road distance.
        scale = route_miles / cum[-1] if cum[-1] > 0 else 1.0

        pad = corridor_miles / 69.0 + 0.05
        pad_lon = pad / max(np.cos(np.radians(r_lat.mean())), 0.2)
        in_box = ((self.lat >= r_lat.min() - pad) & (self.lat <= r_lat.max() + pad)
                  & (self.lon >= r_lon.min() - pad_lon) & (self.lon <= r_lon.max() + pad_lon))
        idx = np.nonzero(in_box)[0]
        if not len(idx):
            return []

        tree = cKDTree(to_unit_vectors(r_lat, r_lon))
        chord, nearest = tree.query(to_unit_vectors(self.lat[idx], self.lon[idx]))
        off = chord_to_miles(chord)
        keep = off <= corridor_miles

        out = [
            Candidate(int(self.ids[i]), float(cum[n] * scale), float(d), float(self.price[i]))
            for i, n, d in zip(idx[keep], nearest[keep], off[keep])
        ]
        out.sort(key=lambda c: (c.mile, c.price))
        return out


def get_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                rows = list(FuelStation.objects.values_list(
                    "id", "latitude", "longitude", "retail_price"))
                _index = StationIndex(rows)
    return _index


def reset_index():
    global _index
    with _lock:
        _index = None
