"""Cost-optimal fuel-stop planner.

Pure Python, no Django/DB dependency, so the core algorithm is unit-testable in
isolation.

The geographic route is fixed (one OpenRouteService call), so every candidate
station is reduced to two numbers: its **distance-along-route** (how many miles
from the start it sits) and its **off-route offset** (how far it is from the
road). The car only moves forward along the route; the freedom is *which*
stations to refuel at and *how much* to buy at each.

Why a detour cost, and why a graph search (Dijkstra) instead of a plain greedy
------------------------------------------------------------------------------
Stations sit *near* the route, not exactly on it, so stopping at one costs a
small detour (you leave the highway and rejoin it). The real driving distance
between two consecutive refuel stops is therefore:

    drive_distance(a, b) = (distance_along_b - distance_along_a)   # highway gap
                           + detour_share * offset_a               # leaving a
                           + detour_share * offset_b               # entering b

where ``detour_share = detour_factor / 2`` splits each station's round-trip
detour across the leg arriving at it and the leg leaving it. That detour is a
*fixed* cost paid only when you actually stop at a station, which a simple
"always drive to the cheapest station" greedy cannot weigh against the per-gallon
saving (a station you only buy a little at shouldn't justify a long detour). So
we solve the true minimum-cost problem as a shortest-path search.

How the graph is built (this is the DP / Dijkstra)
--------------------------------------------------
* A SEARCH STATE (a node in the graph) is the pair:
      (stop_index, fuel_remaining_miles)
  meaning "I am parked at station `stop_index` with `fuel_remaining_miles` of
  driving range left in the tank". Fuel is measured in *miles of range* (gallons
  x mpg) and is rounded to a grid (`fuel_quantum_miles`) so the number of states
  is finite.
* The START state is (first station, 0 miles) — we arrive at the first station
  near the origin with an empty tank.
* The GOAL state is (destination, any fuel) — we've reached the finish.
* An EDGE from a station does two things: (a) buy some fuel there at its price,
  then (b) drive to a later station (or the destination) whose leg is within
  range. We only ever try TWO buy amounts per edge:
     - buy just enough to reach the next stop, or
     - fill the tank completely.
  For a constant per-gallon price the cheapest plan always uses one of those two
  extremes, so trying both is enough and keeps the search small.
* An EDGE's COST is the dollars spent on the fuel bought = gallons_bought x price.
* Dijkstra explores states cheapest-first and finds the minimum-cost path from
  START to GOAL. Because the detour distance is baked into every edge, a
  cheap-but-far station is only chosen when its saving beats its detour cost.
  We then walk the path backwards to read off which stations were used and how
  many gallons were bought at each.

Assumption: the trip is taken to begin by fueling at the first station near the
origin (the short origin -> first-station hop is assumed covered by the
departure tank); all fuel from there on is purchased optimally. Vehicle
constants are overridable per call.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Optional

# --- Floating-point tolerances ---------------------------------------------
# Real numbers on a computer are not stored exactly (e.g. 0.1 + 0.2 is not
# exactly 0.3), so comparing distances or costs with a bare `>` or `==` can give
# the wrong answer when two values are "really" equal. We therefore compare with
# a tiny tolerance. DISTANCE_TOLERANCE_MILES keeps a leg that is *exactly* the
# tank range from being wrongly rejected as "too far"; COST_TOLERANCE_USD avoids
# treating two essentially-equal costs as different during the search.
DISTANCE_TOLERANCE_MILES = 1e-9
COST_TOLERANCE_USD = 1e-7


@dataclass
class Candidate:
    """A fuel station projected onto the route."""
    price: float            # USD per gallon
    distance_along: float   # miles from the origin along the route
    offset: float           # miles off the route (one-way, perpendicular)
    meta: dict = field(default_factory=dict)  # name/address/lat/lng/etc.


@dataclass
class PlannedStop:
    candidate: Candidate
    gallons: float          # gallons purchased here
    cost: float             # USD spent here


@dataclass
class FuelPlan:
    feasible: bool
    total_distance_miles: float
    total_gallons: float
    total_cost: float
    stops: list[PlannedStop]
    error: Optional[str] = None


class InfeasibleRoute(Exception):
    """Raised when a larger-than-range gap cannot be bridged by any station."""


def _drive_distance_miles(
    earlier_stop: Candidate, later_stop: Candidate, detour_share: float
) -> float:
    """Real driving distance between two consecutive refuel stops, including the
    detour off the route to leave the earlier one and enter the later one."""
    highway_gap = later_stop.distance_along - earlier_stop.distance_along
    detour = detour_share * (earlier_stop.offset + later_stop.offset)
    return highway_gap + detour


def plan_fuel_stops(
    total_distance_miles: float,
    candidates: list[Candidate],
    *,
    max_range_miles: float = 500.0,
    mpg: float = 10.0,
    detour_factor: float = 2.0,
    fuel_quantum_miles: float = 2.5,
) -> FuelPlan:
    """Return the minimum-cost set of fuel stops for the route.

    Raises `InfeasibleRoute` if a gap larger than `max_range_miles` cannot be
    bridged by any station.

    `fuel_quantum_miles` rounds the carried-fuel state to a grid so the search
    space stays finite (continuous left-over fuel would otherwise create endless
    states). Fuel is rounded *down* (so we never over-state the range we have),
    which keeps the cost accurate to well under a dollar per stop.
    """
    detour_share = detour_factor / 2.0
    stations = sorted(candidates, key=lambda c: c.distance_along)

    origin = Candidate(0.0, 0.0, 0.0, {"node": "origin"})
    destination = Candidate(0.0, total_distance_miles, 0.0, {"node": "destination"})

    # No stations at all: only feasible if the whole trip fits within one tank.
    if not stations:
        if total_distance_miles <= max_range_miles + DISTANCE_TOLERANCE_MILES:
            return FuelPlan(True, total_distance_miles, 0.0, 0.0, [])
        raise InfeasibleRoute(
            f"No fuel stations within reach and the route is "
            f"{total_distance_miles:.0f} mi > {max_range_miles:.0f} mi range."
        )

    # Feasibility: no gap between consecutive reachable points may exceed the
    # range (origin -> first station -> ... -> last station -> destination).
    reachable_chain = [origin] + stations + [destination]
    for earlier, later in zip(reachable_chain, reachable_chain[1:]):
        gap = _drive_distance_miles(earlier, later, detour_share)
        if gap > max_range_miles + DISTANCE_TOLERANCE_MILES:
            raise InfeasibleRoute(
                f"Gap of {gap:.0f} mi between consecutive reachable points "
                f"exceeds the {max_range_miles:.0f} mi range."
            )

    # The graph's points: every station (where we can buy) plus the destination
    # (the goal). The journey begins at the first station with an empty tank.
    route_points = stations + [destination]
    destination_index = len(stations)

    def round_fuel_down(fuel_miles: float) -> float:
        """Round fuel (miles of range) down onto the quantum grid."""
        steps = math.floor(fuel_miles / fuel_quantum_miles + DISTANCE_TOLERANCE_MILES)
        return max(0.0, steps * fuel_quantum_miles)

    def state_key(stop_index: int, fuel_miles: float) -> tuple[int, int]:
        """A hashable identity for a search state (used to dedupe states)."""
        return stop_index, int(round(fuel_miles / fuel_quantum_miles))

    # cheapest_cost[state] = (cost_to_reach, previous_state, gallons_bought_to_get_here)
    start_state = (0, 0.0)  # (first station, tank level in miles ( 0 initially)
    cheapest_cost: dict[tuple[int, int], tuple[float, Optional[tuple], float]] = {
        state_key(*start_state): (0.0, None, 0.0)
    }
    # Priority queue ("frontier") ordered by cost-so-far: (cost, stop_index, fuel_miles).
    frontier: list[tuple[float, int, float]] = [(0.0, 0, 0.0)]
    destination_state: Optional[tuple[int, float]] = None

    while frontier:
        cost_so_far, stop_index, fuel_miles = heapq.heappop(frontier)
        # Skip stale queue entries we've already beaten.
        if cost_so_far > cheapest_cost[state_key(stop_index, fuel_miles)][0] + COST_TOLERANCE_USD:
            continue
        if stop_index == destination_index:
            destination_state = (stop_index, fuel_miles)
            break

        current = route_points[stop_index]
        for next_index in range(stop_index + 1, len(route_points)):
            next_point = route_points[next_index]
            # Points are sorted by distance-along, so once the highway gap alone
            # exceeds the range no farther point is reachable either -> stop.
            # This bounds how many successors we examine to "stations within one
            # tank ahead".
            highway_gap = next_point.distance_along - current.distance_along
            if highway_gap > max_range_miles:
                break
            leg_distance = _drive_distance_miles(current, next_point, detour_share)
            if leg_distance > max_range_miles + DISTANCE_TOLERANCE_MILES:
                continue

            # Two buy options for the fuel to carry onto this leg:
            #   (A) buy just enough to reach the next stop
            #   (B) fill the tank completely here, then drive
            buy_just_enough = max(0.0, leg_distance - fuel_miles)
            fill_the_tank = max_range_miles - fuel_miles
            for fuel_to_buy_miles in (buy_just_enough, fill_the_tank):
                if fuel_to_buy_miles < -COST_TOLERANCE_USD:
                    continue
                fuel_after_leg = round_fuel_down(
                    fuel_miles + fuel_to_buy_miles - leg_distance
                )
                if fuel_after_leg < -DISTANCE_TOLERANCE_MILES:
                    continue
                gallons_bought = fuel_to_buy_miles / mpg
                purchase_cost = gallons_bought * current.price
                next_key = state_key(next_index, fuel_after_leg)
                cost_to_next = cost_so_far + purchase_cost
                known = cheapest_cost.get(next_key)
                if known is None or cost_to_next < known[0] - COST_TOLERANCE_USD:
                    cheapest_cost[next_key] = (
                        cost_to_next, (stop_index, fuel_miles), gallons_bought
                    )
                    heapq.heappush(frontier, (cost_to_next, next_index, fuel_after_leg))

    assert destination_state is not None, "search failed despite feasibility check"

    # Walk the cheapest path backwards, summing the gallons bought at each stop.
    gallons_by_stop: dict[int, float] = {}
    state = destination_state
    while True:
        _, previous_state, gallons_bought = cheapest_cost[state_key(*state)]
        if previous_state is None:
            break
        if gallons_bought > 0:
            bought_at = previous_state[0]
            gallons_by_stop[bought_at] = gallons_by_stop.get(bought_at, 0.0) + gallons_bought
        state = previous_state

    planned_stops: list[PlannedStop] = []
    total_gallons = 0.0
    total_cost = 0.0
    for stop_index in sorted(gallons_by_stop):
        gallons = gallons_by_stop[stop_index]
        if gallons <= COST_TOLERANCE_USD:
            continue
        cost = gallons * route_points[stop_index].price
        total_gallons += gallons
        total_cost += cost
        planned_stops.append(
            PlannedStop(route_points[stop_index], round(gallons, 4), round(cost, 2))
        )

    return FuelPlan(
        feasible=True,
        total_distance_miles=total_distance_miles,
        total_gallons=round(total_gallons, 4),
        total_cost=round(total_cost, 2),
        stops=planned_stops,
    )
