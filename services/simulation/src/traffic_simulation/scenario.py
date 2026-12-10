"""YAML scenario configs and deterministic demand; no SUMO import needed.

Every simulation is driven by a scenario config: network, demand, seed,
duration, step length, teleport setting and controller. Named scenarios live in
the packaged registry (``scenarios/<id>.yaml``). Same config + seed + SUMO
version gives identical results.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import math
from pathlib import Path
import random
import xml.etree.ElementTree as ET

from .controllers import CONTROLLERS, ControllerConfig
from .network import NetworkSpec, route_choices

FORMAT = "traffic-ai/scenario@1"
SCENARIO_DIR = Path(__file__).parent / "scenarios"
GENERATORS = {"grid"}


@dataclass(frozen=True)
class Config:
    scenario_id: str = "medium"
    network: NetworkSpec = field(default_factory=NetworkSpec)
    demand_vph: float = 600            # vehicles/hour per external entry
    duration: float = 600
    seed: int = 42
    step_length: float = 1
    # SUMO --time-to-teleport: seconds a vehicle may stay blocked before SUMO
    # teleports it. -1 disables teleports (gridlock then stays visible as queues).
    time_to_teleport: float = -1
    controller: ControllerConfig = field(default_factory=ControllerConfig)
    gui: bool = False                  # runtime display option, not part of the scenario
    source_sha256: str | None = None   # hash of the YAML file the config came from

    def __post_init__(self):
        if not isinstance(self.scenario_id, str) or not self.scenario_id:
            raise ValueError("scenario_id must be a non-empty string")
        if not isinstance(self.network, NetworkSpec):
            raise ValueError("network must be a NetworkSpec")
        if not _finite_positive(self.demand_vph):
            raise ValueError("demand vehicles_per_hour_per_entry must be a positive number")
        if not all(_finite_positive(x) for x in (self.duration, self.step_length)):
            raise ValueError("duration and step length must be finite and positive")
        if self.step_length > self.duration:
            raise ValueError("step length exceeds duration")
        if not _whole_steps(self.duration, self.step_length):
            raise ValueError("duration must be a whole number of steps")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or not 0 <= self.seed <= 2147483647:
            raise ValueError("seed must be an integer in [0, 2147483647]")
        if not (self.time_to_teleport == -1 or _finite_positive(self.time_to_teleport)):
            raise ValueError("time_to_teleport must be -1 (disabled) or a positive number of seconds")
        c = self.controller
        if c.type not in CONTROLLERS:
            raise ValueError(f"controller type must be one of {sorted(CONTROLLERS)}")
        if not all(_finite_positive(x) for x in (c.interval_s, c.min_green_s, c.max_green_s)):
            raise ValueError("controller interval_s, min_green_s and max_green_s must be positive")
        if c.min_green_s > c.max_green_s:
            raise ValueError("controller min_green_s exceeds max_green_s")
        if not _whole_steps(c.interval_s, self.step_length):
            raise ValueError("controller interval_s must be a whole number of steps")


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
    if data["format"] != FORMAT:
        raise ValueError(f"unsupported scenario format {data['format']!r}; expected {FORMAT!r}")
    if expected_id is not None and data["id"] != expected_id:
        raise ValueError(f"scenario id {data['id']!r} does not match file name {expected_id!r}")
    _check_keys("network", data["network"], _NETWORK_KEYS, _NETWORK_REQUIRED)
    network = dict(data["network"])
    if network.pop("generator") not in GENERATORS:
        raise ValueError(f"network generator must be one of {sorted(GENERATORS)}")
    _check_keys("demand", data["demand"], _DEMAND_KEYS, _DEMAND_KEYS)
    _check_keys("controller", data["controller"], _CONTROLLER_KEYS, {"type"})
    return Config(
        scenario_id=data["id"],
        network=NetworkSpec(**network),
        demand_vph=data["demand"]["vehicles_per_hour_per_entry"],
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
    time_to_teleport, gui, controller_type); ``None`` values are ignored.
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
    if controller_type is not None:
        overrides["controller"] = replace(config.controller, type=controller_type)
    return replace(config, **overrides)


def write_routes(config: Config, path: Path):
    rng = random.Random(config.seed)
    choices = route_choices(config.network)
    entries = {}
    for route in choices:
        entries.setdefault(route[0], []).append(route)
    vehicles = []
    rate = config.demand_vph / 3600
    for entry, routes in sorted(entries.items()):
        time = rng.expovariate(rate)
        while time < config.duration:
            vehicles.append((time, rng.choice(routes)))
            time += rng.expovariate(rate)
    root = ET.Element("routes")
    ET.SubElement(root, "vType", id="car", accel="2.6", decel="4.5", sigma="0.5", length="5", minGap="2.5", maxSpeed="13.89")
    for index, (time, route) in enumerate(sorted(vehicles)):
        vehicle = ET.SubElement(root, "vehicle", id=f"v{index}", type="car", depart=f"{time:.6f}", departLane="best", departSpeed="max")
        ET.SubElement(vehicle, "route", edges=" ".join(route))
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
