"""Offline geocoding of the OPIS fuel-station list.

The source CSV gives each station a *name, address, city, state, price* but no
coordinates, and the "addresses" are highway-exit descriptions
(e.g. ``I-44, EXIT 283 & US-69``) that street geocoders cannot resolve. We
therefore geocode at **city + state** granularity, trying the cheapest source
first and only falling back to the rate-limited paid API for whatever is left:

    Tier 0 - US Census Gazetteer   (free, offline, US only)
    Tier 1 - Nominatim / OpenStreetMap (free, online, US + Canada)
    Tier 2 - OpenRouteService geocoder (paid/quota-limited; used last)

Resolved city centroids are cached in ``data/city_coords.csv`` so repeat runs
never re-call any API. The final per-station result is written to
``data/fuel-prices-geocoded.csv`` (committed), so a reviewer just imports it.

Documented approximation: all stations in a city share that city's centroid.
Given the source data has no street-level coordinates, this is an intentional,
clearly-bounded trade-off (stations are near their city; the corridor buffer and
detour model absorb the small error).
"""
from __future__ import annotations

import csv
import re
import time
from decimal import Decimal
from pathlib import Path

import requests

# State/province codes grouped by country, so we can geocode US and Canadian
# towns against the right country.
US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS",
    "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
    "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV",
    "WI", "WY", "DC", "PR", "VI", "GU", "AS", "MP",
}
CA_PROVINCE_CODES = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT",
}

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_HEADERS = {"User-Agent": "fuelroute-assessment/1.0 (one-time offline geocode)"}
NOMINATIM_DELAY_SECONDS = 1.05  # be polite to the shared free service


def country_for_state(state_code: str) -> str | None:
    """Return 'USA' or 'Canada' for a state/province code, else None."""
    state_code = state_code.strip().upper()
    if state_code in US_STATE_CODES:
        return "USA"
    if state_code in CA_PROVINCE_CODES:
        return "Canada"
    return None


# ---------------------------------------------------------------------------
# Persistent cache of resolved city centroids
# ---------------------------------------------------------------------------
def load_city_coords(path: Path) -> dict[tuple[str, str], tuple[float, float]]:
    """Read the cached city-centroid lookup keyed by (CITY_UPPER, STATE)."""
    city_coords: dict[tuple[str, str], tuple[float, float]] = {}
    if not path.exists():
        return city_coords
    with open(path, newline="") as handle:
        for row in csv.DictReader(handle):
            city_coords[(row["city"], row["state"])] = (
                float(row["lat"]), float(row["lng"])
            )
    return city_coords


def _append_city_coord(path: Path, city: str, state: str,
                       lat: float, lng: float, source: str) -> None:
    """Append one resolved city to the cache file (creating a header if new)."""
    new_file = not path.exists()
    with open(path, "a", newline="") as handle:
        writer = csv.writer(handle)
        if new_file:
            writer.writerow(["city", "state", "lat", "lng", "source"])
        writer.writerow([city, state, f"{lat:.6f}", f"{lng:.6f}", source])


# ---------------------------------------------------------------------------
# Tier 0: US Census Gazetteer (free, offline)
# ---------------------------------------------------------------------------
def load_gazetteer_coords(path: Path) -> dict[tuple[str, str], tuple[float, float]]:
    """Build a (CITY_UPPER, STATE) -> (lat, lng) map from the Census Gazetteer
    places file. Returns an empty map if the file is not present."""
    gazetteer: dict[tuple[str, str], tuple[float, float]] = {}
    if not path.exists():
        return gazetteer
    with open(path, encoding="latin-1") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            row = {key.strip(): value for key, value in row.items()}
            state = row["USPS"].strip().upper()
            full_name = row["NAME"].strip().upper()
            # Also index the bare name without the trailing place-type word.
            bare_name = re.sub(
                r"\s+(CITY|TOWN|VILLAGE|BOROUGH|CDP|MUNICIPALITY)$", "", full_name
            )
            try:
                lat, lng = float(row["INTPTLAT"]), float(row["INTPTLONG"])
            except (KeyError, ValueError):
                continue
            for name in {full_name, bare_name}:
                gazetteer.setdefault((name, state), (lat, lng))
    return gazetteer


# ---------------------------------------------------------------------------
# Tier 1: Nominatim (free, online)
# ---------------------------------------------------------------------------
def nominatim_city(city: str, state: str, country: str):
    """Resolve a city centroid via Nominatim. Returns (lat, lng) or None."""
    try:
        response = requests.get(
            NOMINATIM_URL,
            params={"city": city, "state": state, "country": country,
                    "format": "json", "limit": 1},
            headers=NOMINATIM_HEADERS, timeout=20,
        )
        results = response.json()
        if results:
            return float(results[0]["lat"]), float(results[0]["lon"])
    except (requests.RequestException, ValueError, KeyError):
        return None
    finally:
        time.sleep(NOMINATIM_DELAY_SECONDS)
    return None


# ---------------------------------------------------------------------------
# Tier 2: OpenRouteService geocoder (paid/quota-limited; used last)
# ---------------------------------------------------------------------------
def ors_city(city: str, state: str, country_code: str,
             api_key: str, base_url: str):
    """Resolve a city centroid via the ORS geocoder. Returns (lat, lng) or None.

    `country_code` is an ISO code ('US' or 'CA') for ORS's boundary filter.
    """
    if not api_key:
        return None
    try:
        response = requests.get(
            f"{base_url}/geocode/search",
            params={"api_key": api_key, "text": f"{city}, {state}",
                    "boundary.country": country_code, "size": 1},
            timeout=20,
        )
        response.raise_for_status()
        features = response.json().get("features", [])
        if features:
            lng, lat = features[0]["geometry"]["coordinates"]
            return lat, lng
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None
    return None


# ---------------------------------------------------------------------------
# Build the per-station geocoded cache
# ---------------------------------------------------------------------------
def _dedupe_stations(source_csv: Path) -> dict[tuple[str, str, str], dict]:
    """Collapse the raw rows to one station per (address, city, state), keeping
    the cheapest price seen at that location."""
    cheapest_by_location: dict[tuple[str, str, str], dict] = {}
    with open(source_csv, newline="") as handle:
        for row in csv.DictReader(handle):
            location_key = (row["Address"].strip(), row["City"].strip(),
                            row["State"].strip())
            price = Decimal(row["Retail Price"])
            existing = cheapest_by_location.get(location_key)
            if existing is None or price < existing["price"]:
                cheapest_by_location[location_key] = {
                    "opis_id": row["OPIS Truckstop ID"].strip(),
                    "name": row["Truckstop Name"].strip(),
                    "address": location_key[0],
                    "city": location_key[1],
                    "state": location_key[2],
                    "price": price,
                }
    return cheapest_by_location


def build_geocoded_cache(
    source_csv: Path,
    cache_csv: Path,
    city_coords_csv: Path,
    gazetteer_csv: Path,
    *,
    ors_api_key: str = "",
    ors_base_url: str = "https://api.openrouteservice.org",
    use_nominatim: bool = True,
    use_ors: bool = True,
    log=print,
) -> dict:
    """Geocode every station and write ``fuel-prices-geocoded.csv``.

    Coordinates are resolved cheapest-source-first (Gazetteer -> Nominatim ->
    ORS); only cities still unresolved after the free tiers reach the paid ORS
    geocoder. Returns a small stats dict.
    """
    resolved = load_city_coords(city_coords_csv)  # previously-cached results
    stations = _dedupe_stations(source_csv)

    needed_cities = {
        (station["city"].upper(), station["state"].upper())
        for station in stations.values()
    }

    def still_missing() -> list[tuple[str, str]]:
        return sorted(city for city in needed_cities if city not in resolved)

    # Tier 0 - Census Gazetteer (free, offline).
    gazetteer = load_gazetteer_coords(gazetteer_csv)
    if gazetteer:
        filled = 0
        for city, state in still_missing():
            coord = gazetteer.get((city, state))
            if coord:
                resolved[(city, state)] = coord
                _append_city_coord(city_coords_csv, city, state, *coord, "gazetteer")
                filled += 1
        if filled:
            log(f"Tier 0 (Gazetteer): resolved {filled} cities.")

    # Tier 1 - Nominatim (free, online).
    if use_nominatim:
        targets = [(c, s) for (c, s) in still_missing() if country_for_state(s)]
        if targets:
            log(f"Tier 1 (Nominatim): resolving {len(targets)} cities...")
            filled = 0
            for city, state in targets:
                coord = nominatim_city(city, state, country_for_state(state))
                if coord:
                    resolved[(city, state)] = coord
                    _append_city_coord(city_coords_csv, city, state, *coord, "nominatim")
                    filled += 1
            log(f"Tier 1 (Nominatim): resolved {filled}/{len(targets)} cities.")

    # Tier 2 - OpenRouteService geocoder (paid/quota-limited; used last).
    if use_ors and ors_api_key:
        iso_by_country = {"USA": "US", "Canada": "CA"}
        targets = [(c, s) for (c, s) in still_missing() if country_for_state(s)]
        if targets:
            log(f"Tier 2 (ORS): resolving {len(targets)} remaining cities...")
            filled = 0
            for city, state in targets:
                iso = iso_by_country[country_for_state(state)]
                coord = ors_city(city, state, iso, ors_api_key, ors_base_url)
                if coord:
                    resolved[(city, state)] = coord
                    _append_city_coord(city_coords_csv, city, state, *coord, "ors")
                    filled += 1
            log(f"Tier 2 (ORS): resolved {filled}/{len(targets)} cities.")

    geocoded = dropped = 0
    with open(cache_csv, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["opis_id", "name", "address", "city", "state",
                         "retail_price", "lat", "lng"])
        for station in stations.values():
            coord = resolved.get((station["city"].upper(), station["state"].upper()))
            if coord:
                lat, lng = coord
                writer.writerow([station["opis_id"], station["name"],
                                 station["address"], station["city"],
                                 station["state"], str(station["price"]),
                                 f"{lat:.6f}", f"{lng:.6f}"])
                geocoded += 1
            else:
                dropped += 1

    stats = {"unique_stations": len(stations), "geocoded": geocoded, "dropped": dropped}
    log(f"Geocoded {geocoded}/{len(stations)} stations "
        f"({100 * geocoded / len(stations):.1f}%); {dropped} still unresolved.")
    return stats
