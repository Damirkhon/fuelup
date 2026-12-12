from unittest.mock import patch

from django.urls import reverse
from rest_framework.test import APITestCase

from .routing import Route, RouteNotFound

PAYLOAD = {
    'start_location': {'lat': 41.8781, 'lng': -87.6298},   # Chicago
    'finish_location': {'lat': 32.7767, 'lng': -96.7970},  # Dallas
}
FAKE_ROUTE = Route(
    coordinates=[[-87.6298, 41.8781], [-96.7970, 32.7767]],
    distance_miles=968.17,
    duration_seconds=54461,
    bbox=[-96.7970, 32.7767, -87.6298, 41.8781],
)


# Patch get_route where the view looks it up, so tests never call the real API.
@patch('optimal_route.views.get_route', return_value=FAKE_ROUTE)
class OptimalRouteTests(APITestCase):
    url = reverse('optimal-route')

    def test_returns_route(self, get_route):
        response = self.client.post(self.url, PAYLOAD, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['distance_miles'], 968.2)
        # The view must pass (lat, lng), in that order.
        get_route.assert_called_once_with((41.8781, -87.6298), (32.7767, -96.797))

    def test_rejects_out_of_range_lat(self, get_route):
        bad = {**PAYLOAD, 'start_location': {'lat': 120, 'lng': -87.6298}}
        response = self.client.post(self.url, bad, format='json')
        self.assertEqual(response.status_code, 400)
        get_route.assert_not_called()  # invalid input never costs an API call

    def test_rejects_missing_field(self, get_route):
        response = self.client.post(
            self.url, {'start_location': PAYLOAD['start_location']}, format='json'
        )
        self.assertEqual(response.status_code, 400)
        get_route.assert_not_called()

    def test_no_route_returns_422(self, get_route):
        get_route.side_effect = RouteNotFound()
        response = self.client.post(self.url, PAYLOAD, format='json')
        self.assertEqual(response.status_code, 422)
        self.assertIn('No drivable route', response.json()['detail'])