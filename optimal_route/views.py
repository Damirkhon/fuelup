from decimal import ROUND_HALF_UP, Decimal

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .along_route import RouteIndex, candidate_stations
from .fuel_plan import (
    MAX_RANGE_MILES,
    MILES_PER_GALLON,
    MIN_STOP_SAVINGS_DOLLARS,
    NoFeasiblePlan,
    plan_fuel_stops,
)
from .routing import (
    RouteNotFound,
    RoutingError,
    RoutingQuotaExceeded,
    RoutingTimeout,
    RoutingUnavailable,
    get_route,
)
from .serializers import RouteRequestSerializer

ATTRIBUTION = 'Routing: openrouteservice.org | Map data: © OpenStreetMap contributors'

# One status code and message per failure. Only RouteNotFound is the
# client's fault (4xx); the others are upstream problems (5xx).
ROUTING_ERRORS = {
    RouteNotFound: (
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        'No drivable route exists between these locations.',
    ),
    RoutingTimeout: (
        status.HTTP_504_GATEWAY_TIMEOUT,
        'The routing service took too long to respond. Please try again.',
    ),
    RoutingQuotaExceeded: (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        'Routing capacity is temporarily used up. Please try again later.',
    ),
    RoutingUnavailable: (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        'The routing service is unavailable. Please try again later.',
    ),
}


def route_feature(route):
    return {
        'type': 'Feature',
        'geometry': {'type': 'LineString', 'coordinates': route.coordinates},
        'properties': {'name': 'Route'},
    }


def to_cents(dollars):
    """Round to the cent the way a pump does: half up, using Decimal."""
    return Decimal(str(dollars)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def stop_feature(number, stop, cost):
    station = stop.station
    return {
        'type': 'Feature',
        'geometry': {'type': 'Point', 'coordinates': [station.lng, station.lat]},
        'properties': {
            'stop': number,
            'name': station.name,
            'address': station.address,
            'city': station.city,
            'state': station.state,
            'mile': round(stop.mile, 1),
            'price_per_gallon': round(float(station.price), 3),
            'gallons': round(stop.gallons, 2),
            'cost': cost,
        },
    }


class OptimalRouteView(APIView):
    def post(self, request):
        serializer = RouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        start = (data['start_location']['lat'], data['start_location']['lng'])
        finish = (data['finish_location']['lat'], data['finish_location']['lng'])

        try:
            route = get_route(start, finish)
        except RoutingError as exc:
            code, message = ROUTING_ERRORS.get(
                type(exc), ROUTING_ERRORS[RoutingUnavailable]
            )
            headers = {'Retry-After': '60'} if code == 503 else None
            return Response({'detail': message}, status=code, headers=headers)

        index = RouteIndex(route.coordinates)
        nearby = index.locate(candidate_stations(route.bbox))
        try:
            # Plan in geometry miles, so stop positions and the total agree.
            stops = plan_fuel_stops(nearby, index.total_miles)
        except NoFeasiblePlan as exc:
            return Response(
                {'detail': str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY
            )

        # Each pump transaction is rounded to the cent, and the total is the
        # sum of those, i.e. what the driver actually pays.
        costs = [to_cents(stop.cost) for stop in stops]
        stop_features = [
            stop_feature(number, stop, cost)
            for number, (stop, cost) in enumerate(zip(stops, costs), start=1)
        ]

        # The whole response is valid GeoJSON: paste it into geojson.io to see
        # the trip. 'summary' and 'attribution' are GeoJSON "foreign members".
        return Response({
            'type': 'FeatureCollection',
            'summary': {
                'distance_miles': round(route.distance_miles, 1),
                'duration_hours': round(route.duration_seconds / 3600, 1),
                'fuel_stops': len(stops),
                'gallons_purchased': round(sum(stop.gallons for stop in stops), 2),
                'total_fuel_cost': sum(costs, Decimal('0')),
                'assumptions': {
                    'max_range_miles': MAX_RANGE_MILES,
                    'miles_per_gallon': MILES_PER_GALLON,
                    'starts_with_full_tank': True,
                    'min_stop_savings_dollars': MIN_STOP_SAVINGS_DOLLARS,
                },
            },
            'attribution': ATTRIBUTION,
            'features': [route_feature(route)] + stop_features,
        })