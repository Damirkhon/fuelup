"""Import fuel stations from the OPIS price CSV, with coordinates from GeoNames.

Run once, or again whenever the price file changes:

    uv run python manage.py import_fuel_stations data/fuel-prices.csv \
        --geonames data/US.txt data/CA.txt

Add -v 2 to list every city that could not be matched.
"""
import csv
from decimal import Decimal
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction

from optimal_route.models import FuelStation

# GeoNames uses two-letter codes for US states but numbers for Canadian provinces.
CANADIAN_PROVINCES = {
    '01': 'AB', '02': 'BC', '03': 'MB', '04': 'NB', '05': 'NL',
    '07': 'NS', '08': 'ON', '09': 'PE', '10': 'QC', '11': 'SK',
    '12': 'YT', '13': 'NT', '14': 'NU',
}

# Historical, abandoned and destroyed places can share a name with a real town.
SKIPPED_FEATURE_CODES = {'PPLH', 'PPLQ', 'PPLW'}


def normalize(city):
    """Make 'St. Louis', 'Saint Louis' and '  st louis ' compare equal."""
    city = ' '.join(city.lower().replace('.', '').split())
    if city.startswith('saint '):
        city = 'st ' + city.removeprefix('saint ')
    return city


def load_city_coords(paths):
    """Map (normalized city, state) to (lat, lng) using GeoNames country dumps."""
    best = {}  # (city, state) -> (population, lat, lng)
    for path in paths:
        with open(path, encoding='utf-8') as f:
            for line in f:
                cols = line.rstrip('\n').split('\t')
                # cols[6] is the feature class: 'P' means a populated place.
                if cols[6] != 'P' or cols[7] in SKIPPED_FEATURE_CODES:
                    continue
                country, admin1 = cols[8], cols[10]
                if country == 'US':
                    state = admin1
                elif country == 'CA':
                    state = CANADIAN_PROVINCES.get(admin1)
                else:
                    continue
                if not state:
                    continue
                population = int(cols[14] or 0)
                # Index both the original and the ASCII spelling of the name.
                for name in {cols[1], cols[2]}:
                    key = (normalize(name), state)
                    # Same name twice in one state: keep the bigger place.
                    if key not in best or population > best[key][0]:
                        best[key] = (population, float(cols[4]), float(cols[5]))
    return {key: (lat, lng) for key, (_, lat, lng) in best.items()}


def load_cheapest_stations(path):
    """Return one entry per OPIS ID, keeping its cheapest price."""
    stations = {}
    with open(path, encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            row = {key: value.strip() for key, value in row.items()}
            opis_id = int(row['OPIS Truckstop ID'])
            # Decimal from the string, never from a float, to keep the exact value.
            price = Decimal(row['Retail Price'])
            if opis_id in stations and stations[opis_id]['price'] <= price:
                continue
            stations[opis_id] = {
                'name': row['Truckstop Name'],
                'address': row['Address'],
                'city': row['City'],
                'state': row['State'],
                'rack_id': int(row['Rack ID']),
                'price': price,
            }
    return stations


class Command(BaseCommand):
    help = 'Import fuel stations from the OPIS price CSV, geocoded with GeoNames.'

    def add_arguments(self, parser):
        parser.add_argument('csv', type=Path, help='OPIS fuel price CSV')
        parser.add_argument(
            '--geonames', type=Path, nargs='+', required=True,
            help='GeoNames country dumps, e.g. US.txt CA.txt',
        )

    def handle(self, *args, **options):
        coords = load_city_coords(options['geonames'])
        rows = load_cheapest_stations(options['csv'])

        stations, unmatched = [], set()
        for opis_id, row in rows.items():
            key = (normalize(row['city']), row['state'])
            lat, lng = coords.get(key, (None, None))
            if lat is None:
                unmatched.add((row['city'], row['state']))
            stations.append(FuelStation(opis_id=opis_id, lat=lat, lng=lng, **row))

        # The CSV is a full snapshot, so replace the whole table. The transaction
        # means a failed import leaves the old data untouched.
        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(stations)

        missing = sum(1 for s in stations if s.lat is None)
        self.stdout.write(self.style.SUCCESS(
            f'Imported {len(stations)} stations; {missing} without coordinates '
            f'({len(unmatched)} unmatched cities).'
        ))
        if options['verbosity'] > 1:
            for city, state in sorted(unmatched):
                self.stdout.write(f'  unmatched: {city}, {state}')