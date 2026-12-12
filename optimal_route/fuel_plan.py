"""Choose where to buy fuel along the route, and how much.

The total fuel to buy is fixed: (route miles - miles of fuel at the start) / MPG.
The only question is WHERE each gallon gets bought. The greedy rule, applied
at every station we stop at:

1. If a cheaper station is within one tank's range, buy only enough to reach
   the FIRST such station, and drive there.
2. Otherwise, if the destination is within range, buy only enough to finish.
3. Otherwise, fill the tank (nothing within reach is cheaper than here) and
   drive to the cheapest station within range.

That plan is the cheapest possible, but it treats stops as free, so it will
happily stop to save a few cents. A second pass, drop_small_stops(), removes
stops that save less than MIN_STOP_SAVINGS_DOLLARS.
"""
import math
from dataclasses import dataclass, replace

MAX_RANGE_MILES = 500
MILES_PER_GALLON = 10
# A stop takes 10-15 minutes; one that saves less than this isn't worth it.
MIN_STOP_SAVINGS_DOLLARS = 1.00
# Floating-point arithmetic can leave crumbs like 1e-13 miles; ignore them.
TOLERANCE_MILES = 1e-6


class NoFeasiblePlan(Exception):
    """Somewhere on the route, the next station is beyond the vehicle's range."""


@dataclass(frozen=True)
class FuelStop:
    station: object  # the FuelStation where fuel is bought
    mile: float  # where along the route it is
    gallons: float
    cost: float  # dollars


def plan_fuel_stops(
    stations,
    total_miles,
    start_fuel_miles=MAX_RANGE_MILES,
    min_stop_savings=MIN_STOP_SAVINGS_DOLLARS,
):
    """Plan the fuel stops: the cheapest plan, minus stops not worth making."""
    stops = cheapest_stops(stations, total_miles, start_fuel_miles)
    return drop_small_stops(stops, start_fuel_miles, min_stop_savings)


def cheapest_stops(stations, total_miles, start_fuel_miles=MAX_RANGE_MILES):
    """Return the cheapest list of FuelStops for the trip, in route order.

    stations: StationOnRoute items sorted by mile (from RouteIndex.locate).
    total_miles: length of the route.
    start_fuel_miles: how far the fuel in the tank at the start can go.

    Only stations where fuel is actually bought appear in the result.
    Raise NoFeasiblePlan if the trip can't be completed.
    """
    stops = []
    current = None  # the StationOnRoute we're at; None means the start
    first_ahead = 0  # stations[first_ahead:] are still ahead of us
    position = 0.0  # route mile we're at
    fuel = float(start_fuel_miles)  # how many miles the tank can still take us
    price = math.inf  # price here; nothing can be bought at the start

    while True:
        # How far we could get from here: a full tank if we can buy here,
        # only what's already in the tank if we're at the start.
        reach = MAX_RANGE_MILES if current else fuel
        in_reach = [
            k for k in range(first_ahead, len(stations))
            if stations[k].mile - position <= reach
        ]

        # Rule 1: the first cheaper station within reach.
        cheaper = next(
            (k for k in in_reach if float(stations[k].station.price) < price), None
        )
        if cheaper is not None:
            target = cheaper
            miles_needed = stations[cheaper].mile - position
        # Rule 2: the destination is within reach.
        elif total_miles - position <= reach:
            target = None
            miles_needed = total_miles - position
        # Rule 3: fill up here and drive to the cheapest station within reach.
        elif in_reach:
            target = min(in_reach, key=lambda k: float(stations[k].station.price))
            miles_needed = MAX_RANGE_MILES
        else:
            raise NoFeasiblePlan(
                f'No fuel station within {MAX_RANGE_MILES} miles after mile {position:.0f}.'
            )

        # Buy the difference between what we need and what we have.
        to_buy = miles_needed - fuel
        if to_buy > TOLERANCE_MILES:
            gallons = to_buy / MILES_PER_GALLON
            stops.append(FuelStop(
                station=current.station,
                mile=position,
                gallons=gallons,
                cost=gallons * price,
            ))
            fuel += to_buy

        if target is None:
            return stops  # arrived

        # Drive to the target station.
        fuel -= stations[target].mile - position
        current = stations[target]
        first_ahead = target + 1
        position = current.mile
        price = float(current.station.price)


def drop_small_stops(stops, start_fuel_miles=MAX_RANGE_MILES,
                     min_savings=MIN_STOP_SAVINGS_DOLLARS):
    """Remove stops that save less than min_savings, buying their fuel earlier.

    A stop's savings are what it saves compared with buying the same gallons at
    the stop before it. If that's too little, and the gallons still fit in the
    tank at the previous stop, we buy them there and skip the stop. The trip
    costs slightly more, but has fewer stops.
    """
    stops = list(stops)
    i = 1  # the first stop can't move earlier: nothing is sold at the start
    while i < len(stops):
        previous, stop = stops[i - 1], stops[i]
        previous_price = float(previous.station.price)
        savings = stop.gallons * (previous_price - float(stop.station.price))

        # Fuel in the tank right after buying at the previous stop, in miles.
        bought = sum(s.gallons for s in stops[:i]) * MILES_PER_GALLON
        tank_after_previous = start_fuel_miles + bought - previous.mile
        extra = stop.gallons * MILES_PER_GALLON
        fits = tank_after_previous + extra <= MAX_RANGE_MILES + TOLERANCE_MILES

        if savings < min_savings and fits:
            gallons = previous.gallons + stop.gallons
            stops[i - 1] = replace(previous, gallons=gallons, cost=gallons * previous_price)
            del stops[i]  # don't advance: the next stop now follows `previous`
        else:
            i += 1
    return stops