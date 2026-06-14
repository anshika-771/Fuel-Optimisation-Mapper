"""Unit tests for the core fuel-stop optimizer (pure Python, no DB)."""
import unittest

from routing.services.fuel_planner import (
    Candidate,
    InfeasibleRoute,
    plan_fuel_stops,
)


def C(price, along, offset=0.0, **meta):
    return Candidate(price=price, distance_along=along, offset=offset, meta=meta)


class FuelPlannerTests(unittest.TestCase):

    def test_no_stations_short_trip_is_free(self):
        # Trip fits within a single tank; nothing to buy.
        plan = plan_fuel_stops(300, [], max_range_miles=500, mpg=10)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 0.0)
        self.assertEqual(plan.stops, [])

    def test_no_stations_long_trip_infeasible(self):
        with self.assertRaises(InfeasibleRoute):
            plan_fuel_stops(800, [], max_range_miles=500, mpg=10)

    def test_buy_minimal_then_reach_cheaper(self):
        # Begin at the $5 station (mile 100), a cheaper $2 station at mile 200.
        # Optimal: buy just enough at $5 to roll to $2, then enough to finish.
        plan = plan_fuel_stops(
            300, [C(5.0, 100), C(2.0, 200)], max_range_miles=500, mpg=10
        )
        # 100 mi at $5 -> 10 gal -> $50 ; 100 mi at $2 -> 10 gal -> $20.
        self.assertAlmostEqual(plan.total_gallons, 20.0, places=3)
        self.assertAlmostEqual(plan.total_cost, 70.0, places=2)
        self.assertEqual([round(s.candidate.price, 2) for s in plan.stops], [5.0, 2.0])

    def test_fill_up_when_everything_pricier(self):
        # Short range forces a stop at the pricey middle station; stock up at
        # the cheap first station before it.
        plan = plan_fuel_stops(
            180,
            [C(3.0, 40), C(5.0, 80), C(1.0, 150)],
            max_range_miles=100,
            mpg=10,
        )
        # Hand-computed optimum: 10 gal @ $3 + 1 gal @ $5 + 3 gal @ $1 = $38.
        self.assertAlmostEqual(plan.total_cost, 38.0, places=2)
        self.assertAlmostEqual(plan.total_gallons, 14.0, places=3)

    def test_exact_range_gap_is_feasible(self):
        # Consecutive points exactly `range` apart must still be feasible.
        plan = plan_fuel_stops(
            1000,
            [C(3.0, 500)],
            max_range_miles=500,
            mpg=10,
        )
        self.assertTrue(plan.feasible)
        # origin->500 free; 500->1000 = 500 mi -> 50 gal @ $3 = $150.
        self.assertAlmostEqual(plan.total_cost, 150.0, places=2)

    def test_infeasible_gap_raises(self):
        # 600 mi between the two stations exceeds the 500 mi range.
        with self.assertRaises(InfeasibleRoute):
            plan_fuel_stops(
                1200,
                [C(3.0, 100), C(3.0, 700)],
                max_range_miles=500,
                mpg=10,
            )

    def test_cheap_but_far_station_is_skipped(self):
        # Two cheaper-than-current options ahead at the same place on the route:
        #   A: $3.00, on-route (offset 0)
        #   B: $2.95, but 80 mi off the route (huge detour)
        # The 160 mi round-trip detour to B dwarfs the 5c/gal saving, so the
        # optimizer must use A and never B.
        start = C(4.0, 50)
        on_route_cheap = C(3.00, 220, offset=0.0, name="A")
        far_cheap = C(2.95, 200, offset=80.0, name="B")
        plan = plan_fuel_stops(
            400,
            [start, far_cheap, on_route_cheap],
            max_range_miles=500,
            mpg=10,
            detour_factor=2.0,
        )
        used = {s.candidate.meta.get("name") for s in plan.stops}
        self.assertNotIn("B", used, "should not detour 80 mi for a 5c saving")
        self.assertIn("A", used)

    def test_detour_worth_it_when_saving_is_large(self):
        # Same geometry but B is dramatically cheaper ($1.00 vs $3.00); now the
        # detour pays off and B should be used.
        start = C(4.0, 50)
        on_route = C(3.00, 220, offset=0.0, name="A")
        far_cheap = C(1.00, 200, offset=80.0, name="B")
        plan = plan_fuel_stops(
            400,
            [start, far_cheap, on_route],
            max_range_miles=500,
            mpg=10,
            detour_factor=2.0,
        )
        used = {s.candidate.meta.get("name") for s in plan.stops}
        self.assertIn("B", used, "a $2/gal saving easily beats the detour cost")

    def test_cost_never_exceeds_naive_single_price(self):
        # Sanity: optimal cost <= buying everything at the most expensive stop.
        stations = [C(4.0, 100), C(2.5, 250), C(3.2, 480), C(2.8, 700)]
        plan = plan_fuel_stops(900, stations, max_range_miles=500, mpg=10)
        self.assertTrue(plan.feasible)
        self.assertGreater(plan.total_cost, 0)
        # Most expensive price * gallons-for-the-purchased-distance is an upper bound.
        self.assertLessEqual(plan.total_cost, plan.total_gallons * 4.0 + 1e-6)


if __name__ == "__main__":
    unittest.main()
