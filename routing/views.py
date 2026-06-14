"""API + map viewer for the fuel-optimal route service.

Request flow (``GET /api/route/?start=&finish=``):
    1. geocode start + finish     (cached -> 0 external calls on repeats)
    2. ONE OpenRouteService directions call -> geometry + distance
    3. PostGIS corridor query -> stations near the route
    4. min-cost fuel-stop DP
The whole response is cached by (start, finish) for fast repeats.
"""
from __future__ import annotations

import hashlib

import requests
from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from routing.serializers import RouteQuerySerializer
from routing.services import ors_client
from routing.services.corridor import find_corridor_stations, prune_candidates
from routing.services.fuel_planner import (
    Candidate,
    InfeasibleRoute,
    plan_fuel_stops,
)
from routing.services.geocoding import GeocodeError, geocode


def _build_fuel_stop(planned_stop) -> dict:
    st = planned_stop.candidate.meta["station"]
    return {
        "name": st.name,
        "address": st.address,
        "city": st.city,
        "state": st.state,
        "price_per_gallon": float(st.retail_price),
        "gallons": round(planned_stop.gallons, 2),
        "cost": round(planned_stop.cost, 2),
        "distance_along_miles": round(planned_stop.candidate.distance_along, 1),
        "off_route_miles": round(planned_stop.candidate.offset, 2),
        "lat": st.location.y,
        "lng": st.location.x,
    }


class RouteAPIView(APIView):
    """Compute the cost-optimal fuel route between two US locations."""

    def get(self, request):
        return self._handle(request.query_params)

    def post(self, request):
        return self._handle(request.data)

    def _handle(self, params):
        query = RouteQuerySerializer(data=params)
        query.is_valid(raise_exception=True)
        start_text = query.validated_data["start"]
        finish_text = query.validated_data["finish"]

        cache_key = "route:" + hashlib.md5(
            f"{start_text.lower()}|{finish_text.lower()}".encode()
        ).hexdigest()
        cached = cache.get(cache_key)
        if cached:
            return Response(cached)

        try:
            start = geocode(start_text)
            finish = geocode(finish_text)
            route = ors_client.get_route(
                (start["lng"], start["lat"]),
                (finish["lng"], finish["lat"]),
            )
        except GeocodeError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (ors_client.RoutingError, requests.RequestException) as exc:
            return Response(
                {"error": f"Routing failed: {exc}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        corridor = find_corridor_stations(
            route["coordinates"],
            route["distance_miles"],
            settings.CORRIDOR_BUFFER_MILES,
        )
        corridor = prune_candidates(
            corridor, settings.CANDIDATE_BIN_MILES, settings.CANDIDATE_PER_BIN
        )
        candidates = [
            Candidate(
                price=row["price"],
                distance_along=row["distance_along"],
                offset=row["offset"],
                meta={"station": row["station"]},
            )
            for row in corridor
        ]

        try:
            plan = plan_fuel_stops(
                route["distance_miles"],
                candidates,
                max_range_miles=settings.VEHICLE_MAX_RANGE_MILES,
                mpg=settings.VEHICLE_MPG,
                detour_factor=settings.DETOUR_FACTOR,
            )
        except InfeasibleRoute as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        payload = {
            "start": {"label": start["label"], "lat": start["lat"], "lng": start["lng"]},
            "finish": {"label": finish["label"], "lat": finish["lat"], "lng": finish["lng"]},
            "route": {"type": "LineString", "coordinates": route["coordinates"]},
            "total_distance_miles": round(route["distance_miles"], 1),
            "total_gallons": plan.total_gallons,
            "total_fuel_cost": plan.total_cost,
            "num_stops": len(plan.stops),
            "fuel_stops": [_build_fuel_stop(s) for s in plan.stops],
            "vehicle": {
                "max_range_miles": settings.VEHICLE_MAX_RANGE_MILES,
                "mpg": settings.VEHICLE_MPG,
            },
        }
        cache.set(cache_key, payload, settings.ROUTE_CACHE_TTL)
        return Response(payload)


def map_view(request):
    """Render the Leaflet map viewer (it calls the API client-side)."""
    return render(request, "routing/map.html")
