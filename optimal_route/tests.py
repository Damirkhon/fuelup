from django.urls import reverse
from rest_framework.test import APITestCase

PAYLOAD = {
    'start_location': {'lat': 39.6542, 'lng': 66.9597},
    'finish_location': {'lat': 41.2995, 'lng': 69.2401},
}


class OptimalRouteTests(APITestCase):
    url = reverse('optimal-route')

    def test_returns_locations(self):
        response = self.client.post(self.url, PAYLOAD, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), PAYLOAD)

    def test_rejects_out_of_range_lat(self):
        bad = {**PAYLOAD, 'start_location': {'lat': 120, 'lng': 66.9597}}
        response = self.client.post(self.url, bad, format='json')
        self.assertEqual(response.status_code, 400)

    def test_rejects_missing_field(self):
        response = self.client.post(self.url, {'start_location': PAYLOAD['start_location']}, format='json')
        self.assertEqual(response.status_code, 400)
