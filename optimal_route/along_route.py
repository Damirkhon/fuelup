"""Find the fuel stations along a route, and where along it each one sits.

Comparing every station with every route segment would take ~36 million
distance calculations for Chicago -> Dallas. Instead:

1. Measure the route: cumulative miles at every point.
2. Resample it to one point every half mile, so the nearest *point* is
   always within a quarter mile of the nearest *segment*.
3. Put those points in a KD-tree, a spatial index that finds the nearest
   point in O(log n) time instead of checking every point.
4. For each candidate station, ask the tree for the nearest route point
   within the corridor. That point's mile is the station's mile.
"""
import math
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from .models import FuelStation

EARTH_RADIUS_MILES = 3958.8
MILES_PER_DEGREE = 2 * math.pi * EARTH_RADIUS_MILES / 360  # ~69.1
SAMPLE_SPACING_MILES = 0.5
CORRIDOR_MILES = 5.0


@dataclass(frozen=True)
class StationOnRoute:
    station: FuelStation
    mile: float  # distance along the route from the start
    off_route_miles: float  # distance to the nearest point of the route


def to_unit_vectors(lats, lngs):
    """Convert lat/lng degrees into (x, y, z) points on a sphere of radius 1.

    Straight-line distance between these points grows with the distance
    over the Earth's surface, so an ordinary KD-tree finds the true nearest
    neighbours, with no map-projection distortion.
    """
    lat = np.radians(lats)
    lng = np.radians(lngs)
    return np.column_stack((
        np.cos(lat) * np.cos(lng),
        np.cos(lat) * np.sin(lng),
        np.sin(lat),
    ))


def cumulative_miles(lats, lngs):
    """Distance along the line at each of its points (haversine formula)."""
    lat = np.radians(lats)
    lng = np.radians(lngs)
    a = (
        np.sin(np.diff(lat) / 2) ** 2
        + np.cos(lat[:-1]) * np.cos(lat[1:]) * np.sin(np.diff(lng) / 2) ** 2
    )
    segments = 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))
    return np.concatenate(([0.0], np.cumsum(segments)))


class RouteIndex:
    """A route prepared for fast "where is this station along it?" lookups."""

    def __init__(self, coordinates):
        points = np.asarray(coordinates, dtype=float)  # GeoJSON order: [lng, lat]
        lngs, lats = points[:, 0], points[:, 1]
        miles = cumulative_miles(lats, lngs)
        self.total_miles = float(miles[-1])

        # Evenly spaced samples, plus the exact end of the route.
        self.sample_miles = np.append(
            np.arange(0, self.total_miles, SAMPLE_SPACING_MILES), self.total_miles
        )
        sample_lats = np.interp(self.sample_miles, miles, lats)
        sample_lngs = np.interp(self.sample_miles, miles, lngs)
        self.tree = cKDTree(to_unit_vectors(sample_lats, sample_lngs))

    def locate(self, stations, corridor_miles=CORRIDOR_MILES):
        """Return the stations within the corridor, sorted by route mile."""
        if not stations:
            return []
        points = to_unit_vectors([s.lat for s in stations], [s.lng for s in stations])
        # The tree measures straight lines through the sphere (chords),
        # so convert the corridor from surface miles to chord length.
        max_chord = 2 * math.sin(corridor_miles / (2 * EARTH_RADIUS_MILES))
        chords, indexes = self.tree.query(points, distance_upper_bound=max_chord)

        found = []
        for station, chord, index in zip(stations, chords, indexes):
            if math.isinf(chord):  # no route point within the corridor
                continue
            found.append(StationOnRoute(
                station=station,
                mile=float(self.sample_miles[index]),
                off_route_miles=2 * EARTH_RADIUS_MILES * math.asin(chord / 2),
            ))
        found.sort(key=lambda s: s.mile)
        return found


def candidate_stations(bbox, corridor_miles=CORRIDOR_MILES):
    """Stations inside the route's bounding box, widened by the corridor.

    A cheap first cut that uses the (lat, lng) index. The lat/lng range
    filters also skip stations without coordinates (NULL never matches).
    """
    min_lng, min_lat, max_lng, max_lat = bbox
    pad_lat = corridor_miles / MILES_PER_DEGREE
    # A degree of longitude gets shorter away from the equator. Use the
    # route's highest latitude so the padding is never too small.
    cos_lat = math.cos(math.radians(max(abs(min_lat), abs(max_lat))))
    pad_lng = corridor_miles / (MILES_PER_DEGREE * cos_lat)
    return list(FuelStation.objects.filter(
        lat__range=(min_lat - pad_lat, max_lat + pad_lat),
        lng__range=(min_lng - pad_lng, max_lng + pad_lng),
    ))
