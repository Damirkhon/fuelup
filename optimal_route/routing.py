"""Client for the OpenRouteService (ORS) directions API.

The rest of the app only uses get_route(), the Route it returns and the
exceptions below. Nothing outside this module knows ORS exists, so swapping
the routing provider later means changing this file only.
"""
import logging
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

DIRECTIONS_URL = (
    'https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson'
)
METERS_PER_MILE = 1609.344

# Roads rarely change, so a route can be reused for a day. Fuel stops are NOT
# cached: they are recomputed on every request (milliseconds), so new prices
# apply immediately after a re-import.
ROUTE_CACHE_SECONDS = 24 * 60 * 60
# 4 decimal places is about 11 meters: requests that close share one route.
COORDINATE_DECIMALS = 4

# (connect, read) timeouts in seconds. requests has NO default timeout:
# without one, a hung routing server would block our worker forever.
TIMEOUT = (3.05, 10)


class RoutingError(Exception):
    """Base class for everything that can go wrong while getting a route."""


class RouteNotFound(RoutingError):
    """Valid coordinates, but no drivable route between them (client's input)."""


class RoutingTimeout(RoutingError):
    """The routing service did not answer in time."""


class RoutingQuotaExceeded(RoutingError):
    """Our API key ran out of requests, per minute or per day."""


class RoutingUnavailable(RoutingError):
    """Any other upstream failure: outage, 5xx, unexpected response."""


@dataclass(frozen=True)
class Route:
    coordinates: list  # [lng, lat] pairs, GeoJSON order
    distance_miles: float
    duration_seconds: float
    bbox: list  # [min_lng, min_lat, max_lng, max_lat]


def route_cache_key(start, finish):
    # The 'v1' lets us invalidate every cached route at once if the Route
    # format ever changes: bump it to 'v2' and old entries are never read.
    return 'route:v1:{:.4f},{:.4f}:{:.4f},{:.4f}'.format(*start, *finish)


def get_route(start, finish):
    """Return the driving Route between two (lat, lng) points, cached."""
    start = tuple(round(value, COORDINATE_DECIMALS) for value in start)
    finish = tuple(round(value, COORDINATE_DECIMALS) for value in finish)
    key = route_cache_key(start, finish)

    route = cache.get(key)
    if route is None:
        # Errors propagate before cache.set, so failures are never cached.
        route = fetch_route(start, finish)
        cache.set(key, route, ROUTE_CACHE_SECONDS)
    return route


def fetch_route(start, finish):
    """Ask ORS for the driving Route between two (lat, lng) points."""
    if not settings.ORS_API_KEY:
        # Our misconfiguration, not an outage: fail loudly with a 500.
        raise ImproperlyConfigured('Set the ORS_API_KEY environment variable.')

    try:
        response = requests.post(
            DIRECTIONS_URL,
            json={
                # GeoJSON order: longitude first.
                'coordinates': [[start[1], start[0]], [finish[1], finish[0]]],
                'instructions': False,  # we never use turn-by-turn steps
            },
            headers={'Authorization': settings.ORS_API_KEY},
            timeout=TIMEOUT,
        )
    except requests.Timeout as exc:
        raise RoutingTimeout() from exc
    except requests.RequestException as exc:  # DNS failure, refused connection...
        raise RoutingUnavailable() from exc

    if response.status_code == 429:
        raise RoutingQuotaExceeded()
    if response.status_code == 404:
        # ORS uses 404 for "no route between the points" (code 2009) and
        # "no road near a point" (code 2010), e.g. a point in a lake.
        raise RouteNotFound()
    if not response.ok:
        logger.error('ORS returned %s: %s', response.status_code, response.text[:500])
        raise RoutingUnavailable()

    try:
        feature = response.json()['features'][0]
        summary = feature['properties']['summary']
        return Route(
            coordinates=feature['geometry']['coordinates'],
            distance_miles=summary['distance'] / METERS_PER_MILE,
            duration_seconds=summary['duration'],
            bbox=feature['bbox'],
        )
    except (ValueError, KeyError, IndexError) as exc:
        logger.error('Unexpected ORS response: %s', response.text[:500])
        raise RoutingUnavailable() from exc
