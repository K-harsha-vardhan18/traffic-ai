"""YAML scenario configs and deterministic demand; no SUMO import needed.

Every simulation is driven by a scenario config: network, demand, seed,
duration, step length, teleport setting and controller. Named scenarios live in
the packaged registry (``scenarios/<id>.yaml``). Same config + seed + SUMO
version gives identical results.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
import math
from pathlib import Path
import random
import xml.etree.ElementTree as ET

from . import demand as demand_model, vehicles as vehicle_model
from .baselines import settings_of
from .controllers import ControllerConfig, controller_class
from .demand import Demand, DemandProfile, parse_profile
from .network import NetworkSpec, lane_shares

FORMAT = "traffic-ai/scenario@1"             # one constant demand rate
FORMAT_2 = "traffic-ai/scenario@2"           # also allows demand.profile (decision 0012)
FORMAT_3 = "traffic-ai/scenario@3"           # also allows demand.vehicle_shares (decision 0015)
FORMAT_4 = "traffic-ai/scenario@4"           # also allows network.turn_lanes and network.turn_share (decision 0024)
FORMATS = (FORMAT, FORMAT_2, FORMAT_3, FORMAT_4)
SCENARIO_DIR = Path(__file__).parent / "scenarios"
# SUMO car-following models a run may use (change 11, decision 0026); the first is SUMO's default.
CAR_FOLLOWING = ("Krauss", "IDM")
GENERATORS = {"grid"}


@dataclass(frozen=True)
class Config:
    scenario_id: str = "medium"
    network: NetworkSpec = field(default_factory=NetworkSpec)
    # Vehicles/hour per external entry. With a profile: the middle of its base range (display only).
    demand_vph: float = 600
    duration: float = 600
    seed: int = 42
    step_length: float = 1
    # SUMO --time-to-teleport: seconds a vehicle may stay blocked before SUMO
    # teleports it. -1 disables teleports (gridlock then stays visible as queues).
    time_to_teleport: float = -1
    controller: ControllerConfig = field(default_factory=ControllerConfig)
    gui: bool = False                  # runtime display option, not part of the scenario
    source_sha256: str | None = None   # hash of the YAML file the config came from
    demand_profile: DemandProfile | None = None    # ranges the seed draws from; None = constant demand
    vehicle_shares: vehicle_model.Shares | None = None    # [min, max] share per type; None = cars only
    # Driving model of every vehicle; for evaluation only, not part of the scenario file (decision 0026).
    car_following: str = CAR_FOLLOWING[0]

    def __post_init__(self):
        if not isinstance(self.scenario_id, str) or not self.scenario_id:
            raise ValueError("scenario_id must be a non-empty string")
        if not isinstance(self.network, NetworkSpec):
            raise ValueError("network must be a NetworkSpec")
        if not _finite_positive(self.demand_vph):
            raise ValueError("demand vehicles_per_hour_per_entry must be a positive number")
        if not (self.demand_profile is None or isinstance(self.demand_profile, DemandProfile)):
            raise ValueError("demand_profile must be a DemandProfile")
        if self.vehicle_shares is not None:
            if self.demand_profile is None:
                raise ValueError("demand.vehicle_shares needs a demand.profile")
            vehicle_model.check_shares(self.vehicle_shares)
            vehicle_model.check_time_gaps([vehicle_model.CAR, *self.vehicle_shares], self.step_length)
        if not all(_finite_positive(x) for x in (self.duration, self.step_length)):
            raise ValueError("duration and step length must be finite and positive")
        if self.step_length > self.duration:
            raise ValueError("step length exceeds duration")
        if not _whole_steps(self.duration, self.step_length):
            raise ValueError("duration must be a whole number of steps")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or not 0 <= self.seed <= 2147483647:
            raise ValueError("seed must be an integer in [0, 2147483647]")
        if self.car_following not in CAR_FOLLOWING:
            raise ValueError(f"car_following must be one of {list(CAR_FOLLOWING)}, not {self.car_following!r}")
        if not (self.time_to_teleport == -1 or _finite_positive(self.time_to_teleport)):
            raise ValueError("time_to_teleport must be -1 (disabled) or a positive number of seconds")
        c = self.controller
        controller_class(c.type)       # refuses unknown types
        if not all(_finite_positive(x) for x in (c.interval_s, c.min_green_s, c.max_green_s)):
            raise ValueError("controller interval_s, min_green_s and max_green_s must be positive")
        if c.min_green_s > c.max_green_s:
            raise ValueError("controller min_green_s exceeds max_green_s")
        if not _whole_steps(c.interval_s, self.step_length):
            raise ValueError("controller interval_s must be a whole number of steps")
        settings_of(c)                 # refuses settings the controller does not have


def _finite_positive(x) -> bool:
    return not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x) and x > 0


def _whole_steps(total, step) -> bool:
    return math.isclose(total / step, round(total / step), abs_tol=1e-8)


def available_scenarios() -> list[str]:
    return sorted(path.stem for path in SCENARIO_DIR.glob("*.yaml"))


_TOP_KEYS = {"format", "id", "description", "network", "demand", "seed", "duration_s",
             "step_length_s", "time_to_teleport_s", "controller"}
_REQUIRED = {"format", "id", "network", "demand", "seed", "duration_s", "step_length_s", "controller"}
_DEMAND_KEYS = {"vehicles_per_hour_per_entry"}
_NETWORK_KEYS = {"id", "generator", "rows", "columns", "spacing_m", "arm_length_m",
                 "boundary_length_m", "lanes_per_direction", "speed_mps"}
_NETWORK_KEYS_4 = _NETWORK_KEYS | {"turn_lanes", "turn_share"}
_NETWORK_REQUIRED = {"id", "generator", "rows", "columns"}
_CONTROLLER_KEYS = {"type", "interval_s", "min_green_s", "max_green_s"}


def _check_keys(section: str, data, allowed: set, required: set = frozenset()) -> None:
    if not isinstance(data, dict):
        raise ValueError(f"{section} must be a mapping")
    unknown = set(data) - allowed
    if unknown:
        raise ValueError(f"{section}: unknown keys {sorted(unknown)}")
    missing = set(required) - set(data)
    if missing:
        raise ValueError(f"{section}: missing keys {sorted(missing)}")


def parse_scenario(text: str, expected_id: str | None = None) -> Config:
    """Parse and strictly validate one scenario YAML document."""
    import yaml
    data = yaml.safe_load(text)
    _check_keys("scenario", data, _TOP_KEYS, _REQUIRED)
    if data["format"] not in FORMATS:
        raise ValueError(f"unsupported scenario format {data['format']!r}; expected one of {list(FORMATS)}")
    if expected_id is not None and data["id"] != expected_id:
        raise ValueError(f"scenario id {data['id']!r} does not match file name {expected_id!r}")
    _check_keys("network", data["network"], _NETWORK_KEYS_4 if data["format"] == FORMAT_4 else _NETWORK_KEYS, _NETWORK_REQUIRED)
    network = dict(data["network"])
    if network.pop("generator") not in GENERATORS:
        raise ValueError(f"network generator must be one of {sorted(GENERATORS)}")
    profile = shares = None
    if data["format"] != FORMAT and isinstance(data["demand"], dict) and "profile" in data["demand"]:
        # A profile or a constant rate, not both.
        _check_keys("demand", data["demand"], {"profile", "vehicle_shares"} if data["format"] in (FORMAT_3, FORMAT_4) else {"profile"})
        profile = parse_profile(data["demand"]["profile"])
        if "vehicle_shares" in data["demand"]:
            shares = data["demand"]["vehicle_shares"]
            if isinstance(shares, dict):
                shares = {name: tuple(v) if isinstance(v, list) else v for name, v in shares.items()}
            vehicle_model.check_shares(shares)
    else:
        _check_keys("demand", data["demand"], _DEMAND_KEYS, _DEMAND_KEYS)
    _check_keys("controller", data["controller"], _CONTROLLER_KEYS, {"type"})
    return Config(
        scenario_id=data["id"],
        network=NetworkSpec(**network),
        demand_vph=profile.mean_base_vph if profile else data["demand"]["vehicles_per_hour_per_entry"],
        demand_profile=profile,
        vehicle_shares=shares,
        duration=data["duration_s"],
        seed=data["seed"],
        step_length=data["step_length_s"],
        time_to_teleport=data.get("time_to_teleport_s", -1),
        controller=ControllerConfig(**data["controller"]),
        source_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def load_scenario(name: str | None = None, path: Path | None = None, **overrides) -> Config:
    """Load a registry scenario by name, or a YAML file by path, then apply overrides.

    Overrides use Config field names (seed, duration, step_length,
    time_to_teleport, gui, car_following, controller_type, controller_settings); ``None`` values are ignored.
    """
    if (name is None) == (path is None):
        raise ValueError("give exactly one of a scenario name or a scenario file path")
    if name is not None:
        if name not in available_scenarios():
            raise ValueError(f"unknown scenario {name!r}; choose from {available_scenarios()}")
        path, expected = SCENARIO_DIR / f"{name}.yaml", name
    else:
        expected = None
    config = parse_scenario(Path(path).read_text(encoding="utf-8"), expected)
    overrides = {k: v for k, v in overrides.items() if v is not None}
    controller_type = overrides.pop("controller_type", None)
    controller_settings = overrides.pop("controller_settings", None)
    if controller_type is not None or controller_settings is not None:
        overrides["controller"] = replace(config.controller, type=controller_type or config.controller.type,
                                          settings=controller_settings)
    return replace(config, **overrides)


def average_lane_vph(config: Config) -> dict[str, float]:
    """Vehicles per hour on every incoming lane in an average run, as a traffic survey would give them.

    From the scenario's ranges and routes only; the seed is not used (decision 0020)."""
    entries = demand_model.entry_routes(config.network)
    weights = demand_model.entry_weights(config.network)
    profile = config.demand_profile
    per_entry = profile.average_vph(config.duration, len(entries)) if profile else config.demand_vph
    roads: dict[str, float] = {}
    for entry, routes in entries.items():
        for route, weight in zip(routes, weights[entry]):
            for road in route[:-1]:
                roads[road] = roads.get(road, 0.0) + per_entry * weight
    lanes, shares = config.network.lanes_per_road, lane_shares(config.network)
    return {f"{road}_{i}": flow * shares[f"{road}_{i}"] for road, flow in sorted(roads.items()) for i in range(lanes)}


def drawn_demand(config: Config) -> Demand:
    """The run's actual demand: what its seed draws from the profile, or the constant rate."""
    if config.demand_profile is None:
        return Demand({entry: config.demand_vph for entry in demand_model.entry_routes(config.network)})
    return demand_model.draw(config.demand_profile, config.seed, config.duration, config.network)


def demand_document(config: Config) -> dict:
    """demand.json (decisions 0012, 0015)."""
    document = demand_model.document(drawn_demand(config), config.scenario_id, config.seed, config.duration)
    counts = Counter(kind for _, _, kind in scheduled_vehicles(config))
    return document | {
        "vehicle_shares": vehicle_model.draw_shares(config.vehicle_shares, config.seed) if config.vehicle_shares else None,
        "vehicles_by_type": {name: counts[name] for name in vehicle_model.TYPES if counts[name]},
    }


def scheduled_vehicles(config: Config) -> list[tuple[float, tuple[str, ...], str]]:
    """(departure time, route, vehicle type) of every ordinary vehicle, in departure order."""
    if config.demand_profile is None:
        arrivals = _constant_arrivals(config)
    else:
        arrivals = demand_model.arrivals(config.demand_profile, drawn_demand(config), config.seed, config.duration,
                                         config.network)
    kinds = [vehicle_model.CAR] * len(arrivals)
    if config.vehicle_shares:
        kinds = vehicle_model.assign_types(vehicle_model.draw_shares(config.vehicle_shares, config.seed),
                                           config.seed, len(arrivals))
    return [(time, route, kind) for (time, route), kind in zip(arrivals, kinds)]


def _constant_arrivals(config: Config) -> list[tuple[float, tuple[str, ...]]]:
    rng = random.Random(config.seed)
    pick = demand_model.route_picker(config.network)
    vehicles = []
    rate = config.demand_vph / 3600
    for entry in demand_model.entry_routes(config.network):
        time = rng.expovariate(rate)
        while time < config.duration:
            vehicles.append((time, pick(rng, entry)))
            time += rng.expovariate(rate)
    return sorted(vehicles)


def write_routes(config: Config, path: Path):
    """Write SUMO's route file; returns the number of ordinary vehicles (without incidents)."""
    demand = drawn_demand(config)
    vehicles = scheduled_vehicles(config)
    root = ET.Element("routes")
    for name, attributes in vehicle_model.TYPES.items():
        if name == vehicle_model.CAR or name in (config.vehicle_shares or {}):
            ET.SubElement(root, "vType", {"id": name, **attributes})
    elements = []
    for index, (time, route, kind) in enumerate(vehicles):
        vehicle = ET.Element("vehicle", id=f"v{index}", type=kind, depart=f"{time:.6f}", departLane="best", departSpeed="max")
        ET.SubElement(vehicle, "route", edges=" ".join(route))
        elements.append((time, vehicle))
    for incident in demand.incidents:
        # A broken-down car: appears standing on the road, stays for the duration, then drives on.
        vehicle = ET.Element("vehicle", id=incident.vehicle_id, type=vehicle_model.CAR, depart=f"{incident.start_s:.6f}",
                             departLane=incident.lane_id.rsplit("_", 1)[1], departPos=f"{incident.position_m:.2f}",
                             departSpeed="0")
        ET.SubElement(vehicle, "route", edges=" ".join(incident.route))
        ET.SubElement(vehicle, "stop", lane=incident.lane_id, endPos=f"{incident.position_m + 1:.2f}",
                      duration=f"{incident.duration_s:.2f}")
        elements.append((incident.start_s, vehicle))
    # SUMO needs departure order; the sort is stable, so equal times keep the order above.
    root.extend(vehicle for _, vehicle in sorted(elements, key=lambda item: item[0]))
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return len(vehicles)


def scenario_catalog() -> list[dict]:
    """Registered scenarios for the browser's run form (ScenarioCatalog, decision 0008).

    Built from the YAML files at call time, so a new scenario appears without code changes.
    """
    import yaml

    entries = []
    for name in available_scenarios():
        config = load_scenario(name)
        raw = yaml.safe_load((SCENARIO_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
        entries.append({
            "scenario_id": name,
            "description": str(raw.get("description", "")),
            "network_id": config.network.id,
            "intersections": config.network.junction_count,
            "demand_vph_per_entry": config.demand_vph,
            "seed": config.seed,
            "duration_s": config.duration,
            "step_length_s": config.step_length,
            "controller_type": config.controller.type,
        })
    return entries
