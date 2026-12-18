"""Cheapest refuelling plan along a fixed route.

Two layers:

1. ``_greedy`` - the classic "gas station problem" on a line, which is exactly
   cost-optimal for a given set of stations:
     at each station look one full tank ahead;
     * if a cheaper station is in reach, buy only enough to get there;
     * otherwise fill up and drive to the cheapest station in reach.
   The destination counts as a station with price 0, so we arrive empty.

2. ``_choose_stops`` - pure cost-optimal plans tend to make many tiny top-ups
   (saving fractions of a cent per stop). A real driver pays for every stop in
   time, so we add a fixed ``stop_penalty`` (in dollars) per stop and pick the
   set of stops with a dynamic program over (station, fuel in tank), fuel
   measured in whole miles. Each station is one vectorised numpy step, so even a
   coast-to-coast route with hundreds of stations takes a few milliseconds. The
   greedy then sets the exact gallons at the chosen stops.

With stop_penalty=0 the result is the exact cost optimum (checked against a
linear program in the tests).
"""

from bisect import bisect_right
from dataclasses import dataclass

import numpy as np

from .errors import NoFeasiblePlan

EPS = 1e-9
ROUNDING_SLACK = 1.0  # miles; the DP works in whole miles


@dataclass
class Purchase:
    candidate: object      # the station Candidate
    gallons: float
    cost: float
    fuel_on_arrival_miles: float


@dataclass
class Plan:
    purchases: list
    total_cost: float
    total_gallons: float
    start_fuel_miles: float


def plan_fuel_stops(candidates, total_miles, max_range, mpg, start_fuel_miles,
                    stop_penalty=0.0):
    """candidates: objects with .mile and .price, sorted by mile."""
    nodes = _dedupe(candidates, total_miles)
    _check_feasible(nodes, total_miles, max_range, start_fuel_miles)
    if stop_penalty > 0 and nodes:
        nodes = _choose_stops(nodes, total_miles, max_range, mpg, start_fuel_miles,
                              stop_penalty)
    return _greedy(nodes, total_miles, max_range, mpg, start_fuel_miles)


def _dedupe(candidates, total_miles):
    """Keep only the cheapest station at any one mile marker."""
    nodes = []
    for c in candidates:
        if 0 <= c.mile <= total_miles:
            if nodes and abs(nodes[-1].mile - c.mile) < EPS:
                if c.price < nodes[-1].price:
                    nodes[-1] = c
                continue
            nodes.append(c)
    return nodes


def _check_feasible(nodes, total_miles, max_range, start_fuel_miles, slack=0.0):
    prev = 0.0
    for i, pos in enumerate([n.mile for n in nodes] + [total_miles]):
        limit = (start_fuel_miles if i == 0 else max_range) + slack
        if pos - prev > limit + EPS:
            where = "the start" if i == 0 else f"mile {prev:.0f}"
            raise NoFeasiblePlan(
                f"No reachable fuel station: a {pos - prev:.0f}-mile stretch after {where} "
                f"is longer than the vehicle's range of {limit:.0f} miles. Try a wider "
                "corridor_miles."
            )
        prev = pos


def _greedy(nodes, total_miles, max_range, mpg, start_fuel_miles):
    positions = [n.mile for n in nodes] + [total_miles]
    prices = [n.price for n in nodes] + [0.0]  # destination: "free" fuel
    _check_feasible(nodes, total_miles, max_range, start_fuel_miles, slack=ROUNDING_SLACK)
    # Allow the DP's rounding slack without ever buying past a full tank.
    reach_range = max_range + ROUNDING_SLACK

    purchases = []
    fuel = start_fuel_miles - positions[0]
    i, last = 0, len(positions) - 1
    while i < last:
        reach = max(i + 1, bisect_right(positions, positions[i] + reach_range + EPS) - 1)
        target = next((j for j in range(i + 1, reach + 1) if prices[j] < prices[i]), None)
        if target is not None:
            buy = max(0.0, positions[target] - positions[i] - fuel)
        else:
            buy = max(0.0, max_range - fuel)
            target = min(range(i + 1, reach + 1), key=lambda j: (prices[j], -positions[j]))
            # Never plan to arrive below empty (only possible within the slack).
            buy = max(buy, positions[target] - positions[i] - fuel)
        if buy > EPS:
            gallons = buy / mpg
            purchases.append(Purchase(nodes[i], gallons, gallons * prices[i], max(fuel, 0.0)))
        fuel += buy - (positions[target] - positions[i])
        i = target

    return Plan(purchases, sum(p.cost for p in purchases),
                sum(p.gallons for p in purchases), start_fuel_miles)


def _choose_stops(nodes, total_miles, max_range, mpg, start_fuel_miles, stop_penalty):
    """DP over (station, whole miles of fuel). Returns the stations worth stopping at."""
    cap = int(round(max_range))
    levels = np.arange(cap + 1)
    pos = np.round([n.mile for n in nodes] + [total_miles]).astype(int)
    inf = np.inf

    arrive = np.full(cap + 1, inf)
    arrive[int(np.clip(round(start_fuel_miles) - pos[0], 0, cap))] = 0.0
    sources = []  # per station: fuel level on arrival if we bought there, else -1

    for i, node in enumerate(nodes):
        per_mile = node.price / mpg
        t = arrive - per_mile * levels
        best = np.minimum.accumulate(t)
        argbest = np.maximum.accumulate(np.where(t == best, levels, 0))
        buy_cost = stop_penalty + per_mile * levels + best
        better = (buy_cost < arrive - 1e-9) & (argbest < levels)
        after = np.where(better, buy_cost, arrive)
        sources.append(np.where(better, argbest, -1))

        shift = pos[i + 1] - pos[i]
        arrive = np.full(cap + 1, inf)
        if shift <= cap:
            arrive[:cap + 1 - shift] = after[shift:]

    level = int(np.argmin(arrive))
    if not np.isfinite(arrive[level]):
        return nodes  # rounding edge case: fall back to every station

    chosen = []
    for i in range(len(nodes) - 1, -1, -1):
        level += pos[i + 1] - pos[i]           # fuel when leaving station i
        src = int(sources[i][level])
        if src >= 0:
            chosen.append(nodes[i])
            level = src                         # fuel when arriving at station i
    chosen.reverse()
    return chosen
