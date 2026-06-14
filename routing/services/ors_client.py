"""OpenRouteService directions client.

One POST returns the full route geometry plus total distance — this is the
single external routing call the brief asks us to minimize.
"""
from __future__ import annotations

import requests
from django.conf import settings

METERS_PER_MILE = 1609.344


class RoutingError(Exception):
    pass


def get_route(start_lnglat: tuple[float, float],
              finish_lnglat: tuple[float, float],
              profile: str = "driving-hgv") -> dict:
    """Return {'coordinates': [[lng, lat], ...], 'distance_miles': float}.

    `profile` defaults to heavy-goods-vehicle routing (truck-appropriate for
    these truckstops); use "driving-car" for a passenger vehicle.
    """
    if not settings.ORS_API_KEY:
        raise RoutingError("ORS_API_KEY is not configured.")

    resp = requests.post(
        f"{settings.ORS_BASE_URL}/v2/directions/{profile}/geojson",
        json={"coordinates": [list(start_lnglat), list(finish_lnglat)]},
        headers={
            "Authorization": settings.ORS_API_KEY,
            "Content-Type": "application/json",
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    features = data.get("features") or []
    if not features:
        raise RoutingError("No route found between the given locations.")

    route = features[0]
    coordinates = route["geometry"]["coordinates"]
    distance_meters = route["properties"]["summary"]["distance"]
    return {
        "coordinates": coordinates,
        "distance_miles": distance_meters / METERS_PER_MILE,
    }
