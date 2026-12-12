import random
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from .along_route import RouteIndex, StationOnRoute, candidate_stations
from .fuel_plan import (
    MAX_RANGE_MILES,
    MILES_PER_GALLON,
    NoFeasiblePlan,
    cheapest_stops,
    plan_fuel_stops,
)
from .models import FuelStation
from .routing import Route, RouteNotFound, RoutingTimeout, get_route
from .usa import is_in_usa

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


def make_station(opis_id=1, lat=40.5, lng=-90.0, price='3.50', **extra):
    return FuelStation(
        opis_id=opis_id, name=f'Station {opis_id}', address='I-55, EXIT 1',
        city='Testville', state='IL', rack_id=1, price=Decimal(price),
        lat=lat, lng=lng, **extra,
    )


# Patch get_route where the view looks it up, so tests never call the real API.
@patch('optimal_route.views.get_route', return_value=FAKE_ROUTE)
class OptimalRouteViewTests(APITestCase):
    url = reverse('optimal-route')

    def add_station_halfway(self):
        # Halfway along FAKE_ROUTE, so a full tank reaches it and it reaches the end.
        make_station(opis_id=1, lat=37.3274, lng=-92.2134, price='3.00').save()

    def test_returns_plan_as_geojson(self, get_route):
        self.add_station_halfway()
        response = self.client.post(self.url, PAYLOAD, format='json')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['type'], 'FeatureCollection')
        self.assertEqual(body['summary']['distance_miles'], 968.2)
        self.assertEqual(body['summary']['fuel_stops'], 1)
        route, stop = body['features']
        self.assertEqual(route['geometry']['type'], 'LineString')
        self.assertEqual(stop['properties']['name'], 'Station 1')
        self.assertEqual(body['summary']['total_fuel_cost'], stop['properties']['cost'])
        # The view must pass (lat, lng), in that order.
        get_route.assert_called_once_with((41.8781, -87.6298), (32.7767, -96.797))

    def test_impossible_plan_returns_422(self, get_route):
        # No stations at all, and the route is longer than one tank.
        response = self.client.post(self.url, PAYLOAD, format='json')
        self.assertEqual(response.status_code, 422)
        self.assertIn('500 miles', response.json()['detail'])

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

    def test_rejects_location_outside_usa(self, get_route):
        toronto = {**PAYLOAD, 'start_location': {'lat': 43.6532, 'lng': -79.3832}}
        response = self.client.post(self.url, toronto, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('within the USA', str(response.json()['start_location']))
        get_route.assert_not_called()

    def test_no_route_returns_422(self, get_route):
        get_route.side_effect = RouteNotFound()
        response = self.client.post(self.url, PAYLOAD, format='json')
        self.assertEqual(response.status_code, 422)
        self.assertIn('No drivable route', response.json()['detail'])


class RouteIndexTests(SimpleTestCase):
    # A route due north along longitude -90: one degree of latitude, ~69 miles.
    ROUTE = [[-90.0, 40.0], [-90.0, 41.0]]

    def test_measures_route_length(self):
        self.assertAlmostEqual(RouteIndex(self.ROUTE).total_miles, 69.1, delta=0.1)

    def test_locates_station_beside_route(self):
        # Halfway up (~34.5 mi), 0.03 degrees east (~1.6 mi at this latitude).
        [found] = RouteIndex(self.ROUTE).locate([make_station(lat=40.5, lng=-89.97)])
        self.assertAlmostEqual(found.mile, 34.5, delta=0.5)
        self.assertAlmostEqual(found.off_route_miles, 1.6, delta=0.3)

    def test_ignores_station_outside_corridor(self):
        # 0.2 degrees east is ~10.5 miles: outside the 5-mile corridor.
        self.assertEqual(RouteIndex(self.ROUTE).locate([make_station(lat=40.5, lng=-89.8)]), [])

    def test_sorts_by_mile(self):
        north = make_station(opis_id=1, lat=40.9)
        south = make_station(opis_id=2, lat=40.1)
        found = RouteIndex(self.ROUTE).locate([north, south])
        self.assertEqual([f.station.opis_id for f in found], [2, 1])


class CandidateStationsTests(TestCase):
    def test_keeps_stations_in_padded_box_only(self):
        make_station(opis_id=1, lat=40.5, lng=-90.0).save()     # inside the box
        make_station(opis_id=2, lat=40.5, lng=-90.05).save()    # just outside, within padding
        make_station(opis_id=3, lat=45.0, lng=-90.0).save()     # far north
        make_station(opis_id=4, lat=None, lng=None).save()      # never geocoded
        found = candidate_stations([-90.0, 40.0, -90.0, 41.0])
        self.assertEqual(sorted(s.opis_id for s in found), [1, 2])


class FuelPlanTests(SimpleTestCase):
    def on_route(self, opis_id, mile, price):
        return StationOnRoute(make_station(opis_id=opis_id, price=price), mile, 0.0)

    def test_buys_just_enough_to_reach_cheaper_station(self):
        # The puzzle: B at 480 ($3.60), C at 700 ($2.90), finish at 968.
        b = self.on_route(1, 480, '3.60')
        c = self.on_route(2, 700, '2.90')
        stops = plan_fuel_stops([b, c], total_miles=968)
        self.assertEqual([s.mile for s in stops], [480, 700])
        self.assertAlmostEqual(stops[0].gallons, 20.0)
        self.assertAlmostEqual(stops[1].gallons, 26.8)
        self.assertAlmostEqual(sum(s.cost for s in stops), 149.72, places=2)

    def test_no_stops_when_trip_fits_in_tank(self):
        stops = plan_fuel_stops([self.on_route(1, 100, '3.00')], total_miles=400)
        self.assertEqual(stops, [])

    def test_drives_past_expensive_station_when_cheaper_one_is_reachable(self):
        # Pricey at 200, cheap at 450: with a full tank, skip the first one.
        a = self.on_route(1, 200, '4.50')
        b = self.on_route(2, 450, '3.00')
        stops = plan_fuel_stops([a, b], total_miles=900)
        self.assertEqual([s.station.opis_id for s in stops], [2])

    def test_fills_up_when_nothing_cheaper_is_in_reach(self):
        # Cheap at 450, pricier at 800, finish at 1200: fill up at 450,
        # then at 800 buy only what's needed to finish.
        a = self.on_route(1, 450, '3.00')
        b = self.on_route(2, 800, '4.00')
        stops = plan_fuel_stops([a, b], total_miles=1200)
        self.assertEqual([round(s.gallons, 1) for s in stops], [45.0, 25.0])

    def test_raises_when_gap_exceeds_range(self):
        # 300 -> 1000 is 700 miles with no station in between.
        with self.assertRaises(NoFeasiblePlan):
            plan_fuel_stops([self.on_route(1, 300, '3.00')], total_miles=1000)

    def test_drops_stops_that_save_too_little(self):
        # The real Chicago -> Dallas plan: Texarkana saved $0.09 and
        # Caddo Mills $0.07, so their fuel is bought one stop earlier instead.
        stations = [
            self.on_route(1, 318.0, '2.929'),   # Marion, IL
            self.on_route(2, 792.5, '2.857'),   # Texarkana, TX
            self.on_route(3, 805.5, '2.817'),   # Hooks, TX
            self.on_route(4, 927.0, '2.801'),   # Caddo Mills, TX
        ]
        cheapest = plan_fuel_stops(stations, 968.2, min_stop_savings=0)
        self.assertEqual([s.station.opis_id for s in cheapest], [1, 2, 3, 4])

        stops = plan_fuel_stops(stations, 968.2)
        self.assertEqual([s.station.opis_id for s in stops], [1, 3])
        self.assertEqual([round(s.gallons, 2) for s in stops], [30.55, 16.27])
        # Same fuel in total, at most a dollar more per dropped stop.
        self.assertAlmostEqual(sum(s.gallons for s in stops), sum(s.gallons for s in cheapest))
        extra = sum(s.cost for s in stops) - sum(s.cost for s in cheapest)
        self.assertLess(extra, 2 * 1.00)

    def test_never_overfills_the_tank_when_dropping_a_stop(self):
        # A fills up (nothing cheaper in reach), then C is pricier: moving C's
        # fuel back to A would need a 600-mile tank, so both stops stay.
        a = self.on_route(1, 100, '3.00')
        c = self.on_route(2, 550, '3.50')
        b = self.on_route(3, 700, '2.99')
        stops = plan_fuel_stops([a, c, b], total_miles=1000)
        self.assertEqual([s.station.opis_id for s in stops], [1, 2, 3])


class IsInUsaTests(SimpleTestCase):
    # Border cities are the hard cases: a bounding box would get them wrong.
    INSIDE = {
        'Chicago': (41.8781, -87.6298),
        'Detroit': (42.3314, -83.0458),
        'El Paso': (31.7619, -106.4850),
        'San Diego': (32.7157, -117.1611),
        'Point Roberts, WA': (48.9854, -123.0686),  # only reachable via Canada
        'Anchorage': (61.2181, -149.9003),
        'Honolulu': (21.3069, -157.8583),
        'Key West': (24.5551, -81.7800),
    }
    OUTSIDE = {
        'Toronto': (43.6532, -79.3832),
        'Windsor, ON': (42.3149, -83.0364),
        'Ciudad Juarez': (31.6904, -106.4245),
        'Tijuana': (32.5149, -117.0382),
        'Vancouver': (49.2827, -123.1207),
        'Mexico City': (19.4326, -99.1332),
        'London': (51.5074, -0.1278),
    }

    def test_inside(self):
        for city, (lat, lng) in self.INSIDE.items():
            with self.subTest(city):
                self.assertTrue(is_in_usa(lat, lng))

    def test_outside(self):
        for city, (lat, lng) in self.OUTSIDE.items():
            with self.subTest(city):
                self.assertFalse(is_in_usa(lat, lng))


# An in-memory cache, emptied before each test, so tests never share entries
# with each other or with the real cache on disk.
@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
@patch('optimal_route.routing.fetch_route', return_value=FAKE_ROUTE)
class RouteCacheTests(SimpleTestCase):
    START, FINISH = (41.8781, -87.6298), (32.7767, -96.797)

    def setUp(self):
        cache.clear()

    def test_repeated_request_calls_ors_once(self, fetch_route):
        self.assertEqual(get_route(self.START, self.FINISH), FAKE_ROUTE)
        self.assertEqual(get_route(self.START, self.FINISH), FAKE_ROUTE)
        fetch_route.assert_called_once()

    def test_points_a_few_meters_apart_share_a_route(self, fetch_route):
        get_route(self.START, self.FINISH)
        get_route((41.87812, -87.62979), (32.77671, -96.79702))  # ~2 m away
        fetch_route.assert_called_once()

    def test_failures_are_not_cached(self, fetch_route):
        fetch_route.side_effect = [RoutingTimeout(), FAKE_ROUTE]
        with self.assertRaises(RoutingTimeout):
            get_route(self.START, self.FINISH)
        self.assertEqual(get_route(self.START, self.FINISH), FAKE_ROUTE)
        self.assertEqual(fetch_route.call_count, 2)


class GreedyOptimalityTests(SimpleTestCase):
    """Check the greedy against a linear-programming solver on random trips.

    The LP finds the true minimum cost by brute mathematical force. Variable
    x[i] is the miles of fuel bought at station i, and the constraints say the
    tank never runs dry, never overflows, and lasts to the finish.
    """

    def lp_minimum_cost(self, stations, total_miles, start_fuel):
        from scipy.optimize import linprog

        n = len(stations)
        rows, limits = [], []
        for i, station in enumerate(stations):
            # Never run dry: start_fuel + bought before i - mile_i >= 0
            rows.append([-1.0 if j < i else 0.0 for j in range(n)])
            limits.append(start_fuel - station.mile)
            # Never overflow: start_fuel + bought up to i - mile_i <= tank
            rows.append([1.0 if j <= i else 0.0 for j in range(n)])
            limits.append(MAX_RANGE_MILES - start_fuel + station.mile)
        rows.append([-1.0] * n)  # reach the finish
        limits.append(start_fuel - total_miles)
        prices = [float(s.station.price) / MILES_PER_GALLON for s in stations]
        result = linprog(prices, A_ub=rows, b_ub=limits, bounds=[(0, None)] * n)
        return result.fun if result.status == 0 else None

    def test_greedy_matches_linear_programming_optimum(self):
        rng = random.Random(42)  # fixed seed: the same trips on every run
        compared = 0
        for trip in range(300):
            total = rng.uniform(300, 2500)
            miles = sorted(rng.uniform(0, total) for _ in range(rng.randint(1, 40)))
            stations = [
                StationOnRoute(make_station(opis_id=k, price=f'{rng.uniform(2.7, 4.6):.3f}'), mile, 0.0)
                for k, mile in enumerate(miles)
            ]
            start_fuel = rng.choice([MAX_RANGE_MILES, rng.uniform(0, MAX_RANGE_MILES)])
            best = self.lp_minimum_cost(stations, total, start_fuel)
            try:
                greedy = sum(stop.cost for stop in cheapest_stops(stations, total, start_fuel))
            except NoFeasiblePlan:
                greedy = None
            with self.subTest(trip=trip):
                if best is None or greedy is None:
                    self.assertIsNone(best)  # both must agree it's impossible
                    self.assertIsNone(greedy)
                else:
                    compared += 1
                    self.assertAlmostEqual(greedy, best, places=6)
        self.assertGreater(compared, 200)  # most trips must be feasible