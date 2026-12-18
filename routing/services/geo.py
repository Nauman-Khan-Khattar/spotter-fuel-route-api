"""Small geometry helpers (numpy, no GIS stack needed)."""

import numpy as np

EARTH_RADIUS_MILES = 3958.7613


def haversine_miles(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def to_unit_vectors(lat, lon):
    """Lat/lon in degrees -> points on the unit sphere, so a KD-tree can use them."""
    lat, lon = np.radians(lat), np.radians(lon)
    cos_lat = np.cos(lat)
    return np.column_stack((cos_lat * np.cos(lon), cos_lat * np.sin(lon), np.sin(lat)))


def chord_to_miles(chord):
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.clip(chord / 2, 0, 1))


def miles_to_chord(miles):
    return 2 * np.sin(miles / (2 * EARTH_RADIUS_MILES))


def densify(lat, lon, max_step_miles=1.0):
    """Insert points so no segment of the polyline is longer than max_step_miles.

    Returns (lat, lon, cumulative_miles) for the densified line. Interpolation is
    linear in degrees, which is accurate enough over a one-mile step.
    """
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    seg = haversine_miles(lat[:-1], lon[:-1], lat[1:], lon[1:])
    parts = np.maximum(1, np.ceil(seg / max_step_miles).astype(int))

    seg_idx = np.repeat(np.arange(len(seg)), parts)
    # Fraction along each segment: 0, 1/n, ..., (n-1)/n
    starts = np.cumsum(parts) - parts
    frac = (np.arange(parts.sum()) - np.repeat(starts, parts)) / np.repeat(parts, parts)

    d_lat = np.concatenate((lat[seg_idx] + (lat[seg_idx + 1] - lat[seg_idx]) * frac, lat[-1:]))
    d_lon = np.concatenate((lon[seg_idx] + (lon[seg_idx + 1] - lon[seg_idx]) * frac, lon[-1:]))
    step = haversine_miles(d_lat[:-1], d_lon[:-1], d_lat[1:], d_lon[1:])
    cum = np.concatenate(([0.0], np.cumsum(step)))
    return d_lat, d_lon, cum


def thin_line(coords, max_points=1500):
    """Keep at most max_points of a [lon, lat] list (always keeping both ends)."""
    n = len(coords)
    if n <= max_points:
        return coords
    idx = np.unique(np.linspace(0, n - 1, max_points).round().astype(int))
    return [coords[i] for i in idx]
