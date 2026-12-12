# FuelUp

A Django REST API for finding an optimal route with fuel stops.

## Setup

This project requires Python 3.12+ and uses [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run python manage.py migrate
```

### Import fuel station data

The repository includes the fuel price CSV. GeoNames data must be downloaded
separately because it is a public dataset:

1. Download `US.zip` and `CA.zip` from the
   [GeoNames export page](https://download.geonames.org/export/dump/).
2. Extract `US.txt` and `CA.txt` into the `data/` folder next to the CSV.
3. Import the stations:

```bash
uv run python manage.py import_fuel_stations data/fuel_prices.csv \
  --geonames data/US.txt data/CA.txt
```

## Run

```bash
uv run python manage.py runserver
```

The API is available at `POST /api/v1/optimal-route/`:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/optimal-route/ \
  -H "Content-Type: application/json" \
  -d '{
    "start_location": {"lat": 39.6542, "lng": 66.9597},
    "finish_location": {"lat": 41.2995, "lng": 69.2401}
  }'
```

## Tests

```bash
uv run python manage.py test
```
