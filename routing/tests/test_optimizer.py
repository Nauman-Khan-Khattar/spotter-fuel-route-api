from dataclasses import dataclass

from django.test import SimpleTestCase

from routing.services.errors import NoFeasiblePlan
from routing.services.optimizer import plan_fuel_stops


@dataclass
class S:
    mile: float
    price: float
    station_id: int = 0


def plan(stations, total, start_fuel, max_range=500, mpg=10):
    return plan_fuel_stops(stations, total, max_range, mpg, start_fuel)


class OptimizerTests(SimpleTestCase):
    def test_short_trip_needs_no_fuel(self):
        p = plan([S(100, 4.0)], total=300, start_fuel=500)
        self.assertEqual(p.purchases, [])
        self.assertEqual(p.total_cost, 0)

    def test_skips_expensive_station_when_cheaper_one_is_in_reach(self):
        p = plan([S(100, 4.0), S(400, 3.0)], total=800, start_fuel=500)
        self.assertEqual(len(p.purchases), 1)
        self.assertEqual(p.purchases[0].candidate.price, 3.0)
        self.assertAlmostEqual(p.purchases[0].gallons, 30)   # 400 miles left, 100 in tank
        self.assertAlmostEqual(p.total_cost, 90)

    def test_fills_up_when_nothing_cheaper_ahead(self):
        p = plan([S(0, 3.0), S(300, 5.0), S(600, 4.0)], total=900, start_fuel=0)
        got = [(x.candidate.mile, round(x.gallons, 2)) for x in p.purchases]
        self.assertEqual(got, [(0, 50.0), (300, 10.0), (600, 30.0)])
        self.assertAlmostEqual(p.total_cost, 150 + 50 + 120)

    def test_buys_only_what_is_needed_to_finish(self):
        p = plan([S(450, 3.0)], total=700, start_fuel=500)
        self.assertAlmostEqual(p.purchases[0].gallons, 20)  # 250 to go, 50 in tank

    def test_duplicate_mile_markers_keep_cheapest(self):
        p = plan([S(450, 3.5), S(450, 3.0)], total=700, start_fuel=500)
        self.assertEqual(p.purchases[0].candidate.price, 3.0)

    def test_stop_penalty_trades_cents_for_fewer_stops(self):
        stations = [S(10, 3.10), S(30, 3.20), S(400, 3.30), S(420, 3.25)]
        strict = plan(stations, total=900, start_fuel=500)
        practical = plan_fuel_stops(stations, 900, 500, 10, 500, stop_penalty=10)
        self.assertLess(len(practical.purchases), len(strict.purchases))
        self.assertGreaterEqual(practical.total_cost, strict.total_cost - 1e-6)
        self.assertLess(practical.total_cost - strict.total_cost, 10)

    def test_stop_penalty_plans_stay_feasible_and_near_optimal(self):
        import random
        rng = random.Random(11)
        for _ in range(200):
            total = rng.uniform(600, 2500)
            stations = sorted((S(rng.uniform(0, total), round(rng.uniform(3, 5), 2))
                               for _ in range(rng.randint(5, 40))), key=lambda s: s.mile)
            try:
                strict = plan(stations, total, start_fuel=500)
            except NoFeasiblePlan:
                continue
            p = plan_fuel_stops(stations, total, 500, 10, 500, stop_penalty=10)
            self.assertLessEqual(len(p.purchases), len(strict.purchases))
            _assert_never_runs_dry(self, p, total, start_fuel=500, max_range=500)
            # fuel bought + starting tank covers the trip
            self.assertGreaterEqual(p.total_gallons * 10 + 500 + 1.0, total)
            # penalised plan never costs more than strict plan + penalty saved
            saved = (len(strict.purchases) - len(p.purchases)) * 10
            self.assertLessEqual(p.total_cost, strict.total_cost + saved + 1.0)

    def test_gap_longer_than_range_is_infeasible(self):
        with self.assertRaises(NoFeasiblePlan):
            plan([S(400, 3.0)], total=1000, start_fuel=500)

    def test_cannot_reach_first_station(self):
        with self.assertRaises(NoFeasiblePlan):
            plan([S(200, 3.0)], total=600, start_fuel=100)

    def test_matches_brute_force_on_random_routes(self):
        import random
        rng = random.Random(7)
        for _ in range(200):
            total = rng.uniform(600, 2500)
            stations = sorted((S(rng.uniform(0, total), round(rng.uniform(3, 5), 2))
                               for _ in range(rng.randint(5, 25))), key=lambda s: s.mile)
            try:
                got = plan(stations, total, start_fuel=500, max_range=500).total_cost
            except NoFeasiblePlan:
                continue
            self.assertAlmostEqual(got, _lp_optimum(stations, total, 500, 500, 10), places=4)


def _assert_never_runs_dry(test, p, total, start_fuel, max_range, mpg=10):
    fuel, at = start_fuel, 0.0
    for x in p.purchases:
        fuel -= x.candidate.mile - at
        test.assertGreaterEqual(fuel, -1.0)              # 1-mile rounding slack
        fuel += x.gallons * mpg
        test.assertLessEqual(fuel, max_range + 1e-6)     # never over-fill
        at = x.candidate.mile
    test.assertGreaterEqual(fuel - (total - at), -1.0)


def _lp_optimum(stations, total, max_range, start_fuel, mpg):
    """Reference answer from a linear program (scipy), to check the greedy."""
    import numpy as np
    from scipy.optimize import linprog

    pos = [s.mile for s in stations] + [total]
    n = len(stations)
    c = np.array([s.price / mpg for s in stations])
    a_ub, b_ub = [], []
    for k in range(n + 1):  # must not run dry before node k
        row = np.zeros(n); row[:k] = -1
        a_ub.append(row); b_ub.append(start_fuel - pos[k])
    for k in range(n):      # tank never above capacity after buying at k
        row = np.zeros(n); row[:k + 1] = 1
        a_ub.append(row); b_ub.append(max_range - start_fuel + pos[k])
    res = linprog(c, A_ub=np.array(a_ub), b_ub=np.array(b_ub), bounds=[(0, None)] * n,
                  method="highs")
    assert res.status == 0
    return res.fun
