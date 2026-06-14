"""Geocode free-text start/finish locations via OpenRouteService (Pelias).

Results are cached by normalized text so repeat trips don't re-spend the API
budget — typically the only request a repeated route makes is the directions
call (geocodes served from cache).
"""
from __future__ import annotations

import hashlib

import requests
from django.conf import settings
from django.core.cache import cache


class GeocodeError(Exception):
    pass


def geocode(location_text: str) -> dict:
    """Resolve a US place/address string to {'lng', 'lat', 'label'}."""
    location_text = location_text.strip()
    if not location_text:
        raise GeocodeError("Empty location.")

    cache_key = "geocode:" + hashlib.md5(location_text.lower().encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached:
        return cached

    if not settings.ORS_API_KEY:
        raise GeocodeError("ORS_API_KEY is not configured.")

    resp = requests.get(
        f"{settings.ORS_BASE_URL}/geocode/search",
        params={
            "api_key": settings.ORS_API_KEY,
            "text": location_text,
            "boundary.country": "US",
            "size": 1,
        },
        timeout=15,
    )
    resp.raise_for_status()
    features = resp.json().get("features", [])
    if not features:
        raise GeocodeError(f"Could not geocode location: {location_text!r}")

    lng, lat = features[0]["geometry"]["coordinates"]
    result = {
        "lng": lng,
        "lat": lat,
        "label": features[0]["properties"].get("label", location_text),
    }
    cache.set(cache_key, result, settings.ROUTE_CACHE_TTL)
    return result
