"""Random, time-varying demand drawn from a seed (decision 0012); no SUMO import needed.

A scenario's ``demand.profile`` holds ranges (:class:`DemandProfile`). :func:`draw` turns them
and a seed into one concrete :class:`Demand`: a base rate per entry, one peak, short surges and
incidents. The arrival rate of entry e at time t is

    base(e) * peak(t) * surge(e, t)

where the peak rises and falls as a raised cosine and overlapping surges on one entry use the
larger factor. Arrivals are a Poisson process with that rate (thinning).

Every part has its own random stream derived from the seed, so changing one part does not
change what the others draw.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import math
import random
from typing import Any, Mapping

from .network import NetworkSpec, layout, route_choices, weighted_routes
from .seeds import split_of

FORMAT = "traffic-ai/demand@2"      # run artifact demand.json (not a shared contract)
BIN_S = 60
Range = tuple[float, float]


# ---------------------------------------------------------------- ranges (the scenario file)

def _range(name: str, value, low: float, high: float = math.inf, whole: bool = False) -> None:
    """``value`` must be a (min, max) pair inside [low, high]."""
    numbers = isinstance(value, tuple) and len(value) == 2 and all(
        isinstance(x, (int if whole else (int, float))) and not isinstance(x, bool) and math.isfinite(x) for x in value)
    if not numbers:
        raise ValueError(f"{name} must be a [min, max] pair of {'whole ' if whole else ''}numbers")
    if not low <= value[0] <= value[1] <= high:
        raise ValueError(f"{name} must satisfy {low:g} <= min <= max" + (f" <= {high:g}" if high < math.inf else ""))


@dataclass(frozen=True)
class PeakRanges:
    factor: Range                   # multiplies every entry's base at the peak's centre
    centre_fraction: Range          # of the run's duration
    width_s: Range                  # start to end of the peak

    def __post_init__(self):
        _range("peak.factor", self.factor, 1)
        _range("peak.centre_fraction", self.centre_fraction, 0, 1)
        _range("peak.width_s", self.width_s, 1)


@dataclass(frozen=True)
class SurgeRanges:
    count: tuple[int, int]
    factor: Range                   # multiplies one random entry's rate
    start_fraction: Range
    duration_s: Range

    def __post_init__(self):
        _range("surges.count", self.count, 0, whole=True)
        _range("surges.factor", self.factor, 1)
        _range("surges.start_fraction", self.start_fraction, 0, 1)
        _range("surges.duration_s", self.duration_s, 1)


@dataclass(frozen=True)
class IncidentRanges:
    count: tuple[int, int]
    start_fraction: Range
    duration_s: Range
    position_fraction: Range        # along the road, measured from its upstream junction

    def __post_init__(self):
        _range("incidents.count", self.count, 0, whole=True)
        _range("incidents.start_fraction", self.start_fraction, 0, 1)
        _range("incidents.duration_s", self.duration_s, 1)
        # SUMO's lanes are shorter than the junction distance; stay clear of both ends.
        _range("incidents.position_fraction", self.position_fraction, 0.1, 0.9)


@dataclass(frozen=True)
class DemandProfile:
    base_vph_per_entry: Range
    peak: PeakRanges
    surges: SurgeRanges
    incidents: IncidentRanges

    def __post_init__(self):
        _range("base_vph_per_entry", self.base_vph_per_entry, 1)
        for name, kind in _SECTIONS.items():
            if not isinstance(getattr(self, name), kind):
                raise ValueError(f"{name} must be {kind.__name__}")

    @property
    def mean_base_vph(self) -> float:
        return sum(self.base_vph_per_entry) / 2


    def average_vph(self, duration_s: float, entries: int) -> float:
        """Vehicles per hour and entry, averaged over time and over all seeds (decision 0020)."""
        mean = lambda pair: sum(pair) / 2
        # The peak may be longer than a short run, so average its height over the run and its possible centres.
        low, high = self.peak.centre_fraction
        heights = [(1 + math.cos(math.pi * offset)) / 2 if abs(offset) < 1 else 0.0
                   for c in range(21) for t in range(200)
                   for offset in [((t + 0.5) / 200 - (low + (high - low) * c / 20)) * duration_s / (mean(self.peak.width_s) / 2)]]
        peak = 1 + (mean(self.peak.factor) - 1) * sum(heights) / len(heights)
        surges = 1 + mean(self.surges.count) / entries * (mean(self.surges.factor) - 1) * min(1.0, mean(self.surges.duration_s) / duration_s)
        return self.mean_base_vph * peak * surges


_SECTIONS = {"peak": PeakRanges, "surges": SurgeRanges, "incidents": IncidentRanges}


def parse_profile(data: Any) -> DemandProfile:
    """Strict: every key is required, unknown keys are rejected."""
    def section(name, value, kind):
        if not isinstance(value, dict):
            raise ValueError(f"{name} must be a mapping")
        expected = {f.name for f in fields(kind)}
        if set(value) != expected:
            raise ValueError(f"{name}: missing keys {sorted(expected - set(value))}, "
                             f"unknown keys {sorted(map(str, set(value) - expected))}")
        return {key: tuple(v) if isinstance(v, list) else v for key, v in value.items()}

    values = section("demand.profile", data, DemandProfile)
    for name, kind in _SECTIONS.items():
        values[name] = kind(**section(f"demand.profile.{name}", values[name], kind))
    return DemandProfile(**values)


# ---------------------------------------------------------------- one drawn demand

@dataclass(frozen=True)
class Peak:
    factor: float
    centre_s: float
    width_s: float


@dataclass(frozen=True)
class Surge:
    entry: str                      # entry road (edge id), e.g. "W_J1"
    factor: float
    start_s: float
    end_s: float


@dataclass(frozen=True)
class Incident:
    vehicle_id: str                 # "incident<n>"
    road_id: str
    lane_id: str
    start_s: float                  # planned; SUMO inserts the car once the spot is free
    duration_s: float
    position_m: float               # from the road's upstream end
    route: tuple[str, ...]          # where the car drives afterwards


@dataclass(frozen=True)
class Demand:
    base_vph: Mapping[str, float]   # per entry road
    peak: Peak | None = None
    surges: tuple[Surge, ...] = ()
    incidents: tuple[Incident, ...] = ()

    def rate_vph(self, entry: str, time_s: float) -> float:
        rate = self.base_vph[entry]
        if self.peak is not None:
            offset = (time_s - self.peak.centre_s) / (self.peak.width_s / 2)
            if abs(offset) < 1:
                rate *= 1 + (self.peak.factor - 1) * (1 + math.cos(math.pi * offset)) / 2
        return rate * max((s.factor for s in self.surges if s.entry == entry and s.start_s <= time_s < s.end_s),
                          default=1.0)


def entry_routes(network: NetworkSpec) -> dict[str, list[tuple[str, ...]]]:
    routes: dict[str, list[tuple[str, ...]]] = {}
    for route in route_choices(network):
        routes.setdefault(route[0], []).append(route)
    return dict(sorted(routes.items()))


def entry_weights(network: NetworkSpec) -> dict[str, list[float]]:
    """For every entry, the share of its cars that take each of its routes (in ``entry_routes`` order)."""
    weights: dict[str, list[float]] = {}
    for route, weight in weighted_routes(network):
        weights.setdefault(route[0], []).append(weight)
    return dict(sorted(weights.items()))


def route_picker(network: NetworkSpec):
    """``pick(rng, entry)``: a route of the entry, drawn as the network's routes are shared out. Without
    ``turn_share`` all routes of an entry are equally likely, drawn as before decision 0024."""
    routes, weights = entry_routes(network), entry_weights(network)
    if network.turn_share is None:
        return lambda rng, entry: rng.choice(routes[entry])
    return lambda rng, entry: rng.choices(routes[entry], weights[entry])[0]


def _stream(seed: int, part: str) -> random.Random:
    return random.Random(f"{seed}:{part}")      # string seeds hash the same on every platform


def draw(profile: DemandProfile, seed: int, duration_s: float, network: NetworkSpec) -> Demand:
    entries = list(entry_routes(network))
    rng = _stream(seed, "base")
    base = {entry: rng.uniform(*profile.base_vph_per_entry) for entry in entries}

    rng, p = _stream(seed, "peak"), profile.peak
    peak = Peak(factor=rng.uniform(*p.factor), centre_s=rng.uniform(*p.centre_fraction) * duration_s,
                width_s=rng.uniform(*p.width_s))

    rng, s = _stream(seed, "surges"), profile.surges
    surges = []
    for _ in range(rng.randint(*s.count)):
        entry, factor = rng.choice(entries), rng.uniform(*s.factor)
        start = rng.uniform(*s.start_fraction) * duration_s
        surges.append(Surge(entry, factor, start, min(duration_s, start + rng.uniform(*s.duration_s))))

    rng, i = _stream(seed, "incidents"), profile.incidents
    routes = route_choices(network)
    # Roads leading into a signal: every road of a route except its last (the exit).
    roads = sorted({road for route in routes for road in route[:-1]})
    lengths = {edge["id"]: edge["length_m"] for edge in layout(network)["edges"]}
    incidents = []
    for n in range(rng.randint(*i.count)):
        road = rng.choice(roads)
        lane = f"{road}_{rng.randrange(network.lanes_per_road)}"
        route = rng.choice([r for r in routes if road in r[:-1]])
        incidents.append(Incident(f"incident{n}", road, lane, rng.uniform(*i.start_fraction) * duration_s,
                                  rng.uniform(*i.duration_s), rng.uniform(*i.position_fraction) * lengths[road],
                                  route[route.index(road):]))
    return Demand(base, peak, tuple(surges), tuple(incidents))


def arrivals(profile: DemandProfile, demand: Demand, seed: int, duration_s: float,
             network: NetworkSpec) -> list[tuple[float, tuple[str, ...]]]:
    """(departure time, route) of every ordinary vehicle, by thinning a faster Poisson process."""
    vehicles, pick = [], route_picker(network)
    for entry in entry_routes(network):
        times, choices = _stream(seed, f"arrivals:{entry}"), _stream(seed, f"routes:{entry}")
        # An upper bound on the rate that depends on the ranges only, not on this seed's draws.
        ceiling = demand.base_vph[entry] * profile.peak.factor[1] * profile.surges.factor[1]
        time = times.expovariate(ceiling / 3600)
        while time < duration_s:
            if times.random() * ceiling < demand.rate_vph(entry, time):
                vehicles.append((time, pick(choices, entry)))
            time += times.expovariate(ceiling / 3600)
    return sorted(vehicles)


# ---------------------------------------------------------------- demand.json

def document(demand: Demand, scenario_id: str, seed: int, duration_s: float) -> dict[str, Any]:
    """What was drawn, for checking and explaining a run. It contains the future, so it must
    never be used as a forecasting feature or read by a controller."""
    starts = [BIN_S * k for k in range(math.ceil(duration_s / BIN_S))]

    def mean_rate(entry, start):
        seconds = max(1, round(min(BIN_S, duration_s - start)))
        return sum(demand.rate_vph(entry, start + k + 0.5) for k in range(seconds)) / seconds

    return {
        "format": FORMAT,
        "note": "Ground truth including the future: never a forecasting feature or controller input.",
        "scenario_id": scenario_id, "seed": seed, "split": split_of(seed), "duration_s": duration_s,
        "base_vph": dict(demand.base_vph),
        "peak": asdict(demand.peak) if demand.peak else None,
        "surges": [asdict(s) for s in demand.surges],
        "incidents": [{k: v for k, v in asdict(i).items() if k != "route"} for i in demand.incidents],
        "expected_rate": {"bin_s": BIN_S, "bin_start_s": starts,
                          "entries_vph": {e: [mean_rate(e, t) for t in starts] for e in demand.base_vph}},
    }
