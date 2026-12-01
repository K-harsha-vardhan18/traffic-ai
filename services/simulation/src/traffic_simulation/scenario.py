"""Deterministic corridor demand; no SUMO import needed."""
from dataclasses import dataclass
import math
from pathlib import Path
import random
import xml.etree.ElementTree as ET

DEMAND = {"low": 180, "medium": 600, "high": 1200}  # vehicles/hour per entry


@dataclass(frozen=True)
class Config:
    scenario: str = "medium"
    duration: float = 600
    seed: int = 42
    step_length: float = 1
    gui: bool = False
    # SUMO --time-to-teleport: seconds a vehicle may stay blocked before SUMO
    # teleports it. -1 disables teleports (gridlock then stays visible as queues).
    time_to_teleport: float = -1

    def __post_init__(self):
        if not (self.time_to_teleport == -1 or (math.isfinite(self.time_to_teleport) and self.time_to_teleport > 0)):
            raise ValueError("time_to_teleport must be -1 (disabled) or a positive number of seconds")
        if self.scenario not in DEMAND:
            raise ValueError(f"scenario must be one of {list(DEMAND)}")
        if not all(math.isfinite(x) and x > 0 for x in (self.duration, self.step_length)):
            raise ValueError("duration and step length must be finite and positive")
        if self.step_length > self.duration:
            raise ValueError("step length exceeds duration")
        if not math.isclose(self.duration / self.step_length, round(self.duration / self.step_length), abs_tol=1e-8):
            raise ValueError("duration must be a whole number of steps")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or not 0 <= self.seed <= 2147483647:
            raise ValueError("seed must be an integer in [0, 2147483647]")


def route_choices():
    routes = [("W_J1", "J1_J2", "J2_J3", "J3_E"),
              ("E_J3", "J3_J2", "J2_J1", "J1_W")]
    for i in range(1, 4):
        j = f"J{i}"
        for source, opposite in ((f"N{i}", f"S{i}"), (f"S{i}", f"N{i}")):
            routes.append((f"{source}_{j}", f"{j}_{opposite}"))
            east = tuple(f"J{k}_J{k+1}" for k in range(i, 3)) + ("J3_E",)
            west = tuple(f"J{k}_J{k-1}" for k in range(i, 1, -1)) + ("J1_W",)
            routes.extend([(f"{source}_{j}",) + east, (f"{source}_{j}",) + west])
    return routes


def write_routes(config: Config, path: Path):
    rng = random.Random(config.seed)
    choices = route_choices()
    entries = {}
    for route in choices:
        entries.setdefault(route[0], []).append(route)
    vehicles = []
    for entry, routes in sorted(entries.items()):
        time = rng.expovariate(DEMAND[config.scenario] / 3600)
        while time < config.duration:
            vehicles.append((time, rng.choice(routes)))
            time += rng.expovariate(DEMAND[config.scenario] / 3600)
    root = ET.Element("routes")
    ET.SubElement(root, "vType", id="car", accel="2.6", decel="4.5", sigma="0.5", length="5", minGap="2.5", maxSpeed="13.89")
    for index, (time, route) in enumerate(sorted(vehicles)):
        vehicle = ET.SubElement(root, "vehicle", id=f"v{index}", type="car", depart=f"{time:.6f}", departLane="best", departSpeed="max")
        ET.SubElement(vehicle, "route", edges=" ".join(route))
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return len(vehicles)
