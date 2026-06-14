"""Match fuel stations to the route corridor and project them onto it.

The GiST-indexed PostGIS ``dwithin`` query does the scalable part — selecting
only stations within the buffer of the route from ~6.3k nationwide. For that
small candidate set we compute, in pure Python, each station's
**distance-along-route** and **perpendicular offset** (kept as DB-independent
functions so they can be unit-tested without a database).
"""
from __future__ import annotations

import math

EARTH_RADIUS_MILES = 3958.7613


def haversine_miles(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    """Great-circle distance in miles between two lon/lat points."""
    lat1_rad, lat2_rad = math.radians(lat1), math.radians(lat2)
    delta_lat = math.radians(lat2 - lat1)
    delta_lng = math.radians(lng2 - lng1)
    a = (math.sin(delta_lat / 2) ** 2
         + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lng / 2) ** 2)
    return 2 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def cumulative_miles(route_coords: list[list[float]]) -> tuple[list[float], float]:
    """Cumulative distance (miles) at each route vertex, plus the total."""
    cumulative = [0.0]
    for (lng1, lat1), (lng2, lat2) in zip(route_coords, route_coords[1:]):
        cumulative.append(cumulative[-1] + haversine_miles(lng1, lat1, lng2, lat2))
    return cumulative, cumulative[-1]


def _to_local_xy(lng: float, lat: float, reference_lat: float) -> tuple[float, float]:
    """Equirectangular projection to local miles (accurate over short spans)."""
    x = math.radians(lng) * math.cos(math.radians(reference_lat)) * EARTH_RADIUS_MILES
    y = math.radians(lat) * EARTH_RADIUS_MILES
    return x, y


def project_onto_route(
    route_coords: list[list[float]],
    cumulative_distances: list[float],
    point_lnglat: tuple[float, float],
) -> tuple[float, float]:
    """Project a point onto the route polyline.

    Returns (distance_along_miles, perpendicular_offset_miles), choosing the
    route segment the point is closest to.
    """
    point_lng, point_lat = point_lnglat
    nearest_offset = math.inf
    distance_along = 0.0
    for i in range(len(route_coords) - 1):
        (start_lng, start_lat), (end_lng, end_lat) = route_coords[i], route_coords[i + 1]
        reference_lat = (start_lat + end_lat) / 2
        start_x, start_y = _to_local_xy(start_lng, start_lat, reference_lat)
        end_x, end_y = _to_local_xy(end_lng, end_lat, reference_lat)
        point_x, point_y = _to_local_xy(point_lng, point_lat, reference_lat)

        segment_x, segment_y = end_x - start_x, end_y - start_y
        segment_length_sq = segment_x * segment_x + segment_y * segment_y
        if segment_length_sq == 0:
            fraction = 0.0
        else:
            # How far along the segment the point's foot-of-perpendicular falls,
            # clamped to the segment's endpoints.
            fraction = (((point_x - start_x) * segment_x
                         + (point_y - start_y) * segment_y) / segment_length_sq)
            fraction = max(0.0, min(1.0, fraction))

        foot_x = start_x + fraction * segment_x
        foot_y = start_y + fraction * segment_y
        offset = math.hypot(point_x - foot_x, point_y - foot_y)
        if offset < nearest_offset:
            nearest_offset = offset
            segment_miles = cumulative_distances[i + 1] - cumulative_distances[i]
            distance_along = cumulative_distances[i] + fraction * segment_miles
    return distance_along, nearest_offset


def find_corridor_stations(
    route_coords: list[list[float]],
    route_distance_miles: float,
    buffer_miles: float,
) -> list[dict]:
    """Return stations within `buffer_miles` of the route, each annotated with
    its distance-along-route (scaled to the routing API's reported distance)
    and perpendicular offset. Ordered by distance-along-route.
    """
    # Imported here so the geometry helpers above stay import-safe without Django.
    from django.contrib.gis.geos import LineString
    from django.contrib.gis.measure import D

    from routing.models import FuelStation

    route_line = LineString(route_coords, srid=4326)
    nearby_stations = FuelStation.objects.filter(
        location__dwithin=(route_line, D(mi=buffer_miles))
    )

    cumulative_distances, summed_total = cumulative_miles(route_coords)
    # Scale our polyline-summed mileage to the routing engine's reported road
    # distance so along-route positions line up with the headline distance.
    scale = (route_distance_miles / summed_total) if summed_total else 1.0

    corridor = []
    for station in nearby_stations:
        distance_along, offset = project_onto_route(
            route_coords, cumulative_distances, (station.location.x, station.location.y)
        )
        corridor.append({
            "station": station,
            "price": float(station.retail_price),
            "distance_along": distance_along * scale,
            "offset": offset,
        })
    corridor.sort(key=lambda row: row["distance_along"])
    return corridor


def prune_candidates(corridor: list[dict], bin_miles: float, per_bin: int) -> list[dict]:
    """Keep only the cheapest `per_bin` stations per `bin_miles` segment.

    You never refuel at a pricey station when a cheaper one sits within a few
    miles, so dropping dominated stations is loss-free in practice and keeps the
    optimizer fast on dense corridors (e.g. I-95). Coverage is preserved: every
    populated segment still contributes a station, so no new >range gap appears.
    """
    if not corridor:
        return corridor
    stations_by_segment: dict[int, list[dict]] = {}
    for row in corridor:
        segment_index = int(row["distance_along"] // bin_miles)
        stations_by_segment.setdefault(segment_index, []).append(row)

    kept: list[dict] = []
    for stations in stations_by_segment.values():
        stations.sort(key=lambda row: row["price"])
        kept.extend(stations[:per_bin])
    kept.sort(key=lambda row: row["distance_along"])
    return kept
