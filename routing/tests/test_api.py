"""End-to-end API test with the external routing/geocoding calls mocked.

Requires a spatial test database (PostGIS), so it runs in the full environment
(`python manage.py test routing`). No network is used — geocoding and the ORS
directions call are patched, which also asserts the directions API is called
exactly once.
"""
from unittest import mock

from django.contrib.gis.geos import Point
from django.test import TestCase
from django.urls import reverse

from routing.models import FuelStation

# A straight ~east-west route ~700 miles long (so >1 tank, forcing stops).
ROUTE_COORDS = [[-90.0, 40.0], [-95.0, 40.0], [-100.0, 40.0], [-103.0, 40.0]]


def make_station(name, price, lng, lat):
    return FuelStation.objects.create(
        opis_id=1, name=name, address="HWY", city=name, state="XX",
        retail_price=price, location=Point(lng, lat, srid=4326),
    )


class RouteAPITests(TestCase):
    def setUp(self):
        # Three stations sitting on the route at increasing distance.
        make_station("Cheap", "2.000", -95.0, 40.0)
        make_station("Mid", "3.000", -100.0, 40.0)
        make_station("Pricey", "5.000", -103.0, 40.0)

    @mock.patch("routing.views.ors_client.get_route")
    @mock.patch("routing.views.geocode")
    def test_route_returns_stops_and_cost(self, mock_geocode, mock_route):
        mock_geocode.side_effect = [
            {"lng": -90.0, "lat": 40.0, "label": "Start"},
            {"lng": -103.0, "lat": 40.0, "label": "Finish"},
        ]
        mock_route.return_value = {
            "coordinates": ROUTE_COORDS,
            "distance_miles": 700.0,
        }

        resp = self.client.get(
            reverse("route-api"), {"start": "Start", "finish": "Finish"}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()

        # Exactly one routing call (the brief's key constraint).
        self.assertEqual(mock_route.call_count, 1)

        self.assertEqual(data["total_distance_miles"], 700.0)
        self.assertGreater(data["total_fuel_cost"], 0)
        self.assertGreaterEqual(data["num_stops"], 1)
        self.assertEqual(data["route"]["type"], "LineString")
        # Stops carry the fields the map viewer needs.
        stop = data["fuel_stops"][0]
        for fld in ("name", "price_per_gallon", "gallons", "cost",
                    "distance_along_miles", "off_route_miles", "lat", "lng"):
            self.assertIn(fld, stop)

    @mock.patch("routing.views.ors_client.get_route")
    @mock.patch("routing.views.geocode")
    def test_infeasible_gap_returns_422(self, mock_geocode, mock_route):
        # Only one far station, leaving a >500 mi gap to the finish.
        FuelStation.objects.all().delete()
        make_station("Lonely", "3.000", -95.0, 40.0)
        mock_geocode.side_effect = [
            {"lng": -90.0, "lat": 40.0, "label": "Start"},
            {"lng": -110.0, "lat": 40.0, "label": "Finish"},
        ]
        mock_route.return_value = {
            "coordinates": [[-90.0, 40.0], [-110.0, 40.0]],
            "distance_miles": 1100.0,
        }
        resp = self.client.get(
            reverse("route-api"), {"start": "Start", "finish": "Finish"}
        )
        self.assertEqual(resp.status_code, 422, resp.content)
        self.assertIn("error", resp.json())

    def test_missing_params_returns_400(self):
        resp = self.client.get(reverse("route-api"), {"start": "Start"})
        self.assertEqual(resp.status_code, 400)
