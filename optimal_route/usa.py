"""Is a point inside the USA? An offline point-in-polygon test, no API calls.

The boundary is Natural Earth's 1:10m "United States of America" polygon
(public domain), stored in data/usa_boundary.geojson. It includes Alaska,
Hawaii and the islands, and follows the land borders closely enough to tell
Detroit from Windsor and El Paso from Ciudad Juarez.
"""
import json
from functools import cache
from pathlib import Path

import numpy as np
from django.conf import settings

BOUNDARY_FILE = Path(settings.BASE_DIR) / 'data' / 'usa_boundary.geojson'


@cache
def border_edges():
    """Every border segment of the USA, as arrays x1, y1, x2, y2 (lng/lat).

    Loaded from disk once per process, then reused by every request.
    """
    geometry = json.loads(BOUNDARY_FILE.read_text())['geometry']
    polygons = geometry['coordinates']
    if geometry['type'] == 'Polygon':
        polygons = [polygons]
    starts, ends = [], []
    for polygon in polygons:
        for ring in polygon:  # the outline, then any holes
            points = np.asarray(ring, dtype=float)
            starts.append(points[:-1])
            ends.append(points[1:])
    start, end = np.concatenate(starts), np.concatenate(ends)
    return start[:, 0], start[:, 1], end[:, 0], end[:, 1]


def is_in_usa(lat, lng):
    """Ray casting: go east from the point and count how many borders we cross.

    Every time a ray crosses a border it switches between outside and inside,
    so an odd number of crossings means the point is inside. Islands and holes
    need no special handling: all crossings simply add up.
    """
    x1, y1, x2, y2 = border_edges()
    # Only edges that span the point's latitude can cross the eastward ray.
    spans = (y1 > lat) != (y2 > lat)
    x1, y1, x2, y2 = x1[spans], y1[spans], x2[spans], y2[spans]
    # Longitude where each of those edges reaches the point's latitude.
    crossing_lng = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
    return bool(np.count_nonzero(crossing_lng > lng) % 2)
