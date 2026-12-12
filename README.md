# FuelUp

A Django REST API that plans a road trip between two locations in the USA.
It returns the route as a map, the most cost-effective places to fuel up
along the way, and the total fuel cost, for a vehicle with a 500-mile range
that gets 10 miles per gallon.

Each new route costs exactly **one** call to the routing API, and repeated
routes are served from a cache with no API call at all.

## Setup

This project requires Python 3.12+ and uses [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run python manage.py migrate
```

### Routing API key

Routing uses [OpenRouteService](https://openrouteservice.org/). Create a free
API key at [account.heigit.org](https://account.heigit.org/), then put it in a
`.env` file in the project root (the file is git-ignored):

```bash
echo "ORS_API_KEY=your-key-here" > .env
```

### Import fuel station data

The repository includes the fuel price CSV and the USA boundary file. GeoNames
data must be downloaded separately because it is a large public dataset:

1. Download `US.zip` and `CA.zip` from the
   [GeoNames export page](https://download.geonames.org/export/dump/).
2. Extract `US.txt` and `CA.txt` into the `data/` folder next to the CSV.
3. Import the stations:

```bash
uv run python manage.py import_fuel_stations data/fuel-prices.csv \
  --geonames data/US.txt data/CA.txt
```

Expected output:

```
Imported 6738 stations; 54 without coordinates (39 unmatched cities).
```

Add `-v 2` to list the unmatched cities. The import runs once; run it again
whenever the price file changes.

## Run

```bash
uv run --env-file .env python manage.py runserver
```

### Request

`POST /api/v1/optimal-route/` with a start and finish location:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/optimal-route/ \
  -H "Content-Type: application/json" \
  -d '{
    "start_location": {"lat": 41.8781, "lng": -87.6298},
    "finish_location": {"lat": 32.7767, "lng": -96.7970}
  }'
```

### Response

The whole response is a GeoJSON `FeatureCollection`: one `LineString` for the
route and one `Point` per fuel stop. Paste it into [geojson.io](https://geojson.io)
to see the trip on a map. Chicago to Dallas, with the route geometry shortened:

```json
{
  "type": "FeatureCollection",
  "summary": {
    "distance_miles": 968.2,
    "duration_hours": 15.1,
    "fuel_stops": 2,
    "gallons_purchased": 46.82,
    "total_fuel_cost": 135.31,
    "assumptions": {
      "max_range_miles": 500,
      "miles_per_gallon": 10,
      "starts_with_full_tank": true,
      "min_stop_savings_dollars": 1.0
    }
  },
  "attribution": "Routing: openrouteservice.org | Map data: © OpenStreetMap contributors",
  "features": [
    {
      "type": "Feature",
      "geometry": {"type": "LineString", "coordinates": [[-87.629771, 41.8781], "..."]},
      "properties": {"name": "Route"}
    },
    {
      "type": "Feature",
      "geometry": {"type": "Point", "coordinates": [-88.93313, 37.73061]},
      "properties": {
        "stop": 1, "name": "HUCKS FOOD & FUEL #379", "address": "I-57, EXIT 53",
        "city": "Marion", "state": "IL", "mile": 318.0,
        "price_per_gallon": 2.929, "gallons": 30.55, "cost": 89.48
      }
    },
    {
      "type": "Feature",
      "geometry": {"type": "Point", "coordinates": [-94.28853, 33.46623]},
      "properties": {
        "stop": 2, "name": "EXTRA MILE TRUCK STOP", "address": "I-30 EXIT 208",
        "city": "Hooks", "state": "TX", "mile": 805.5,
        "price_per_gallon": 2.817, "gallons": 16.27, "cost": 45.83
      }
    }
  ]
}
```

`summary` and `attribution` are GeoJSON "foreign members": map tools ignore
them and draw the features.

### Errors

| Status | When |
|---|---|
| 400 | Invalid input: a missing field, coordinates out of range, or a location outside the USA |
| 422 | Valid input, but no drivable route connects the points, or a stretch of the route has no fuel station within 500 miles |
| 503 | The routing service is down or out of quota (with a `Retry-After` header) |
| 504 | The routing service did not answer in time |

Invalid input is rejected before the routing call, so it never spends quota.

## How it works

1. **Validate.** Both locations must be inside the USA. This is an offline
   point-in-polygon test (ray casting) against Natural Earth's 1:10m US
   boundary, accurate enough to tell Detroit from Windsor and El Paso from
   Ciudad Juarez. No API call.
2. **Route.** One call to OpenRouteService returns the route geometry and
   distance. Routes are cached for 24 hours, keyed by coordinates rounded to
   about 11 meters.
3. **Find stations along the route.** A bounding-box query (indexed on
   `lat, lng`) gives candidate stations. The route is resampled to one point
   every half mile and put in a KD-tree, so each station's nearest route point
   is found in logarithmic time instead of comparing every station with every
   segment (about 36 million distance calculations for Chicago to Dallas).
   Stations within 5 miles of the route are kept, with their position in
   route miles.
4. **Plan the stops.** A greedy algorithm, applied at each station: if a
   cheaper station is within range, buy just enough to reach the first one;
   otherwise, if the finish is within range, buy just enough to finish;
   otherwise, fill up and go to the cheapest station within range. For a fixed
   route this is optimal, and a test checks it against a linear-programming
   solver on 300 random trips.
5. **Drop stops not worth making.** The cheapest plan treats stops as free, so
   it may stop to save a few cents. A second pass removes stops that save less
   than $1, buying their fuel at the previous stop instead (if it fits in the
   tank there).

Apart from the routing call, a request takes roughly 15 ms in local tests:
locating stations takes under a millisecond, and planning takes well under one.

### Project layout

```
optimal_route/
  routing.py          # OpenRouteService client, typed errors, caching
  usa.py              # Is a point inside the USA? (ray casting)
  along_route.py      # Stations along the route (resampling + KD-tree)
  fuel_plan.py        # Greedy fuel plan + dropping small stops
  views.py            # HTTP layer: validation, errors, GeoJSON response
  management/commands/import_fuel_stations.py
data/
  fuel-prices.csv     # provided fuel prices
  usa_boundary.geojson
```

## Assumptions

- The vehicle starts with a full tank (500 miles of range). The total cost
  covers the fuel bought along the way, and the plan arrives with an empty tank.
- All prices are USD per gallon, including the Canadian stations in the file.
- Some stations appear several times with different prices and no timestamps;
  the cheapest price is kept.
- The data gives highway exits, not coordinates, so each station is placed at
  its city's center (GeoNames). Stations whose city can't be matched (about 1%)
  are skipped.
- A station counts as "along the route" within 5 miles of it. The detour to
  reach it is not added to the distance or cost.
- Only the start and finish must be in the USA. The route itself may cross
  Canada (Detroit to Buffalo, for example).
- Each stop's cost is rounded to the cent, and the total is the sum of those,
  like a driver's receipts.

## Tests

```bash
uv run python manage.py test
```

24 tests cover input validation, the routing client and its error mapping,
caching, the USA check (border cities), the station search, the fuel plan
(including the optimality check against a linear-programming solver) and the
full API response. Tests never call the real routing API.

## Limitations and next steps

- **Exact station positions:** match stations to OpenStreetMap fuel stations
  by name and brand instead of using city centers.
- **Time as a cost:** model each stop's cost inside the optimization (dynamic
  programming) instead of the $1 threshold applied afterwards.
- **Production setup:** Redis for the cache (a settings change), PostGIS for
  spatial queries, environment-based settings (`DEBUG` is on and the secret key
  is the development default).
- **Addresses as input:** accepting addresses needs geocoding, which costs
  extra API calls per request.

## Data sources

- Fuel prices: provided with the assessment.
- City coordinates: [GeoNames](https://www.geonames.org/), licensed under
  CC BY 4.0.
- US boundary: [Natural Earth](https://www.naturalearthdata.com/), public domain.
- Routing: [OpenRouteService](https://openrouteservice.org/); map data
  © OpenStreetMap contributors.