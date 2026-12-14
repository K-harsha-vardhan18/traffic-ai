"""Vehicle and driver types, and the mix a run draws from its seed (decision 0015).

A scenario's ``demand.vehicle_shares`` gives a [min, max] share per type. Each run draws one
share per type; every vehicle that gets none of them is a ``car``. The shares are assumptions,
not counts from a real road.
"""
from __future__ import annotations

from collections.abc import Mapping
import math
import random
from typing import Any

# SUMO vType attributes. "car" is the original type: changing it, or the order of its
# attributes, changes the route files of every scenario.
CAR = "car"
TYPES: dict[str, dict[str, str]] = {
    CAR: dict(accel="2.6", decel="4.5", sigma="0.5", length="5", minGap="2.5", maxSpeed="13.89"),
    "truck": dict(vClass="truck", accel="1.3", decel="4.0", sigma="0.5", tau="1.0", length="12", minGap="2.5",
                  maxSpeed="13.89"),
    # Drives like a long, slow vehicle: there are no bus stops.
    "bus": dict(vClass="bus", accel="1.2", decel="4.0", sigma="0.5", tau="1.0", length="12", minGap="2.5",
                maxSpeed="13.89"),
    # Two kinds of car drivers. speedFactor: normc(mean, deviation, min, max) of the speed limit.
    "cautious": dict(accel="2.0", decel="4.5", sigma="0.7", tau="1.4", length="5", minGap="3.5", maxSpeed="13.89",
                     speedFactor="normc(0.9,0.1,0.7,1.1)"),
    "quick": dict(accel="3.0", decel="4.5", sigma="0.3", tau="1.0", length="5", minGap="2.0", maxSpeed="16",
                  speedFactor="normc(1.1,0.1,0.8,1.3)"),
}
SUMO_DEFAULT_TAU_S = 1.0

Shares = Mapping[str, tuple[float, float]]


def check_shares(shares: Any) -> None:
    if not isinstance(shares, Mapping) or not shares:
        raise ValueError("demand.vehicle_shares must be a mapping of vehicle type to [min, max]")
    unknown = set(shares) - (set(TYPES) - {CAR})
    if unknown:
        raise ValueError(f"demand.vehicle_shares: unknown types {sorted(map(str, unknown))}; "
                         f"choose from {sorted(set(TYPES) - {CAR})} (all other vehicles are {CAR!r})")
    for name, value in shares.items():
        valid = isinstance(value, tuple) and len(value) == 2 and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in value)
        if not valid or not 0 <= value[0] <= value[1] <= 1:
            raise ValueError(f"demand.vehicle_shares.{name} must be [min, max] with 0 <= min <= max <= 1")
    if sum(high for _, high in shares.values()) > 1 + 1e-9:
        raise ValueError("demand.vehicle_shares: the upper ends add up to more than 1")


def check_time_gaps(names, step_length_s: float, types: Mapping[str, Mapping[str, str]] = TYPES) -> None:
    """SUMO drivers react once per step: a desired time gap below the step length makes them crash."""
    for name in names:
        tau = float(types[name].get("tau", SUMO_DEFAULT_TAU_S))
        if tau < step_length_s:
            raise ValueError(f"vehicle type {name!r} keeps a {tau:g} s gap, shorter than the {step_length_s:g} s "
                             "simulation step; SUMO would produce collisions")


def draw_shares(shares: Shares, seed: int) -> dict[str, float]:
    """One share per type, each from its own random stream."""
    return {name: random.Random(f"{seed}:share:{name}").uniform(*shares[name]) for name in TYPES if name in shares}


def assign_types(drawn: Mapping[str, float], seed: int, count: int) -> list[str]:
    """A type for each of ``count`` vehicles, in departure order."""
    rng, result = random.Random(f"{seed}:types"), []
    for _ in range(count):
        u, chosen = rng.random(), CAR
        for name, share in drawn.items():
            if u < share:
                chosen = name
                break
            u -= share
        result.append(chosen)
    return result
