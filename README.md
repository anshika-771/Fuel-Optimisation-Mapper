# Fuel-Optimal Route API

A Django + GeoDjango API that takes a **start** and **finish** location in the
USA and returns the driving route, the **cost-optimal fuel-up stops** along it
(vehicle: 500-mile max range, 10 mpg), and the **total fuel cost** — plus a
Leaflet map viewer to visualise it.

Built for the "Remote Backend Django Engineer – AI & Algorithmic Systems"
assessment.

---

## How it works

```
GET /api/route/?start=New York, NY&finish=Los Angeles, CA
```

1. **Geocode** the start/finish text via OpenRouteService (cached).
2. **One** OpenRouteService directions call → full route geometry + distance.
   (The brief asks to minimise routing-API calls; this is the only one, and
   geocoding is cached so repeat trips make zero extra calls.)
3. **PostGIS corridor query** — a single GiST-indexed `ST_DWithin` finds the
   stations within ~1 mile of the route out of ~6.3k nationwide.
4. **Min-cost fuel-stop optimiser** — a Dijkstra search over `(station,
   fuel-on-arrival)` states picks where and how much to buy.

The whole response is cached by `(start, finish)`.

**Performance:** the corridor query is one indexed PostGIS lookup; before the
optimiser runs, candidates are pruned to the cheapest few per route segment
(a pricey station next to a cheaper one is never used), and the optimiser bounds
its search by capping out-degree to one tank ahead and quantizing the carried-
fuel state. End to end a cross-country route plans in well under a second.

### The data problem (and how it's solved)
The supplied price list (`data/fuel-prices-for-be-assessment.csv`, 8,151 rows /
6,350 unique addresses) has **no coordinates**, and its "addresses" are
highway-exit descriptions (`I-44, EXIT 283 & US-69`) that street geocoders
can't resolve. Geocoding is therefore done **once, offline**, at city+state
granularity, trying the cheapest source first and only paying for what's left:

* **Tier 0 — US Census Gazetteer** (free, offline): ~90% of cities.
* **Tier 1 — Nominatim / OpenStreetMap** (free, online): most of the rest, US
  *and* Canada (the country is picked from the state/province code).
* **Tier 2 — OpenRouteService geocoder** (paid/quota-limited): only the final
  handful of cities the free tiers couldn't resolve.

Resolved centroids are cached in `data/city_coords.csv` (so no API is re-called),
and the final per-station result is committed as `data/fuel-prices-geocoded.csv`
— **100% of stations (6,370), including Canadian ones**. A reviewer never
geocodes anything; `load_stations` just imports it.

### The fuel optimiser
The route is fixed (one routing call), so each station is reduced to a
**distance-along-route** and a perpendicular **off-route offset**. Refueling is
then a minimum-cost problem:

* Stopping at a station costs a **detour** of `2 × offset` miles (pull off +
  rejoin), modelled per leg as `offset_a + (along_b − along_a) + offset_b` and
  charged in both fuel cost and range. So a *cheap-but-far* station is only used
  when its price saving beats the detour cost.
* Solved with a **Dijkstra DP** over `(station, arrival-fuel)` states (optimal
  buying is bang-bang — buy just enough to reach the next stop, or fill the tank
  — so two arrival-fuel levels per edge suffice). A >500-mile gap with no
  station returns a clear `422`.

See `routing/services/fuel_planner.py` for the full write-up.

---

## Setup

**System deps** (GeoDjango): GDAL/GEOS/PROJ.
```bash
# macOS
brew install gdal geos proj
# Debian/Ubuntu
sudo apt-get install gdal-bin libgdal-dev libgeos-dev libproj-dev
```

**Database** (PostGIS via Docker):
```bash
docker compose up -d
```

**App:**
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then set ORS_API_KEY (free: openrouteservice.org/dev)
python manage.py migrate
python manage.py load_stations   # imports the committed geocoded cache
python manage.py runserver
```

---

## Usage

**API:**
```bash
curl "http://localhost:8000/api/route/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA"
```
Response (abridged):
```json
{
  "start": {"label": "New York, NY", "lat": 40.71, "lng": -74.00},
  "finish": {"label": "Los Angeles, CA", "lat": 34.05, "lng": -118.24},
  "route": {"type": "LineString", "coordinates": [[-74.0, 40.7], ...]},
  "total_distance_miles": 2789.5,
  "total_gallons": 251.4,
  "total_fuel_cost": 743.21,
  "num_stops": 5,
  "fuel_stops": [
    {"name": "...", "city": "...", "state": "...", "price_per_gallon": 2.95,
     "gallons": 50.0, "cost": 147.5, "distance_along_miles": 480.2,
     "off_route_miles": 0.4, "lat": 40.1, "lng": -80.3}
  ],
  "vehicle": {"max_range_miles": 500.0, "mpg": 10.0}
}
```

**Map viewer** (for the Loom demo): open
`http://localhost:8000/map/?start=New York, NY&finish=Los Angeles, CA`.

---

## Tests
```bash
# Core algorithm + geometry (no DB needed):
python -m unittest routing.tests.test_fuel_planner routing.tests.test_corridor_geometry
# Full suite incl. the mocked API test (needs the PostGIS test DB):
python manage.py test routing
```

---

## Assumptions & trade-offs
- **Station coordinates are city centroids** (the source has no street coords and
  the addresses are highway-exit text). The 1-mile corridor and detour model
  absorb the small error; stations are near their city.
- **The trip begins by fueling at the first station near the origin**; the short
  origin→first-station hop is assumed covered by the departure tank, and all
  fuel from there on is purchased optimally.
- **Detour distance** uses the straight-line offset (×2 for round trip), which
  under-estimates the true ramp/frontage-road detour — but measuring the real
  detour would need extra routing calls, which the brief forbids. The factor is
  configurable (`DETOUR_FACTOR`).
- All vehicle/planning constants (`VEHICLE_MAX_RANGE_MILES`, `VEHICLE_MPG`,
  `CORRIDOR_BUFFER_MILES`, `DETOUR_FACTOR`) are overridable via env vars.

## Regenerating the geocoded cache (optional)
The cache is committed, so this is not needed to run the app. To rebuild it
(runs the Gazetteer → Nominatim → ORS tiers; needs `ORS_API_KEY` only for the
last tier):
```bash
python manage.py load_stations --rebuild-cache       # all tiers
python manage.py load_stations --rebuild-cache --no-ors   # free tiers only
```
The offline Tier 0 reads `data/gazetteer_places.txt` (the public-domain US
Census Gazetteer places file, bundled).
