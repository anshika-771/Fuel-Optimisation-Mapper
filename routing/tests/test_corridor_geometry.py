"""Unit tests for the DB-independent corridor geometry helpers."""
import unittest

from routing.services.corridor import (
    cumulative_miles,
    haversine_miles,
    project_onto_route,
)

# A simple ~east-west route along the 40th parallel.
ROUTE = [[-100.0, 40.0], [-99.0, 40.0], [-98.0, 40.0], [-97.0, 40.0]]


class CorridorGeometryTests(unittest.TestCase):

    def test_haversine_known_distance(self):
        # 1 degree of longitude at 40N is ~53 miles.
        d = haversine_miles(-100.0, 40.0, -99.0, 40.0)
        self.assertAlmostEqual(d, 53.0, delta=1.5)

    def test_cumulative_is_monotonic(self):
        cum, total = cumulative_miles(ROUTE)
        self.assertEqual(cum[0], 0.0)
        self.assertEqual(len(cum), len(ROUTE))
        self.assertTrue(all(cum[i] < cum[i + 1] for i in range(len(cum) - 1)))
        self.assertAlmostEqual(total, cum[-1], places=6)

    def test_point_on_route_has_zero_offset(self):
        cum, _ = cumulative_miles(ROUTE)
        # A point exactly on the line at lng -98.5.
        along, offset = project_onto_route(ROUTE, cum, (-98.5, 40.0))
        self.assertLess(offset, 0.5)
        # Should sit between vertex 1 and 2's cumulative distances.
        self.assertGreater(along, cum[1])
        self.assertLess(along, cum[2])

    def test_point_off_route_reports_offset(self):
        cum, _ = cumulative_miles(ROUTE)
        # A point ~0.1 deg north of the line (~7 miles).
        along, offset = project_onto_route(ROUTE, cum, (-98.5, 40.1))
        self.assertGreater(offset, 5.0)
        self.assertLess(offset, 9.0)

    def test_along_ordering_matches_position(self):
        cum, _ = cumulative_miles(ROUTE)
        a1, _ = project_onto_route(ROUTE, cum, (-99.5, 40.0))
        a2, _ = project_onto_route(ROUTE, cum, (-97.5, 40.0))
        self.assertLess(a1, a2)


if __name__ == "__main__":
    unittest.main()
