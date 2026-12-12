from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .routing import (
    RouteNotFound,
    RoutingError,
    RoutingQuotaExceeded,
    RoutingTimeout,
    RoutingUnavailable,
    get_route,
)
from .serializers import RouteRequestSerializer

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

        # Temporary response: fuel stops and cost come in the next steps.
        return Response({
            'distance_miles': round(route.distance_miles, 1),
            'duration_hours': round(route.duration_seconds / 3600, 1),
            'route': {'type': 'LineString', 'coordinates': route.coordinates},
        })