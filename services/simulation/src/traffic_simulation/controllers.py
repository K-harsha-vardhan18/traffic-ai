"""Signal controller interface shared by every control strategy.

Every controller (fixed-time, actuated, Max-Pressure, reactive, predictive)
implements :class:`Controller`, so all of them run on identical scenarios.

Safety model: a controller may only set the *remaining duration of the current
green phase* at an intersection. Yellow and all-red phases are never shortened
or skipped, so SUMO's compiled clearance sequence always runs. The runner
checks every command with :func:`validate_commands` before it reaches TraCI.

Information model (decision 0014): a controller knows only what a real intersection measures:
sensor reports, queue estimates made from them, signal states, the time and static network
facts. It never gets exact queues, vehicle ids or positions, the drawn demand or the seed.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.metadata import entry_points
import math
from types import MappingProxyType
from typing import Any, Mapping

from .network import NetworkSpec
from .seeds import split_of
from .sensors import Detector, LaneSensors, LaneSignal, QueueEstimate


@dataclass(frozen=True)
class ControllerConfig:
    type: str = "fixed_time"
    interval_s: float = 5
    min_green_s: float = 5
    max_green_s: float = 60
    # Replaces the controller's tuned settings for one run (decisions 0020, 0021).
    settings: Mapping[str, float | str] | None = None


@dataclass(frozen=True)
class NetworkInfo:
    """Static network facts a controller may use when it is reset."""
    lane_intersections: Mapping[str, str]          # incoming lane id -> intersection id
    phases: Mapping[str, list] = field(default_factory=dict)  # intersection -> SUMO phase dicts
    lane_lengths_m: Mapping[str, float] = field(default_factory=dict)
    detectors: tuple[Detector, ...] = ()           # where the sensors are
    # Intersection -> its phases, and the lane, exit and share of every movement (decision 0019).
    signals: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    # Vehicles per hour on each lane in an average run of the scenario; says nothing about this run.
    average_vph: Mapping[str, float] = field(default_factory=dict)
    # Lane -> its intersection, length and the lanes that feed it (decision 0016), and what the network was
    # generated from, so that a controller can tell which network this is (decision 0021).
    lanes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    spec: NetworkSpec | None = None

    @property
    def intersections(self) -> list[str]:
        return sorted(set(self.lane_intersections.values()))


@dataclass(frozen=True)
class SignalState:
    intersection_id: str
    phase_index: int
    state: str                 # SUMO red/yellow/green string for the phase
    time_in_phase_s: float     # time since this phase started
    remaining_s: float         # time until SUMO's next scheduled switch

    @property
    def is_green(self) -> bool:
        return is_green_state(self.state)


@dataclass(frozen=True)
class Snapshot:
    """Read-only live state handed to a controller at each decision point.

    Sensor data is that of the latest complete interval, which ended at ``sensor_time_s``;
    before the first interval ends it is None and the mappings are empty.
    """
    time_s: float
    signals: Mapping[str, SignalState]
    lane_intersections: Mapping[str, str]
    sensor_time_s: float | None = None
    sensors: Mapping[str, LaneSensors] = field(default_factory=lambda: MappingProxyType({}))     # by lane id
    queues: Mapping[str, QueueEstimate] = field(default_factory=lambda: MappingProxyType({}))    # by lane id
    lane_signals: Mapping[str, LaneSignal] = field(default_factory=lambda: MappingProxyType({}))  # by lane id


@dataclass(frozen=True)
class GreenDurationCommand:
    """Set how many more seconds the current green phase at an intersection lasts."""
    intersection_id: str
    remaining_s: float


def is_green_state(state: str) -> bool:
    """A phase is green if some movement has green and none has yellow."""
    return any(c in "Gg" for c in state) and not any(c in "yY" for c in state)


class Controller(ABC):
    """Base class for every signal controller."""

    name: str = ""
    # False: runs with a test seed are refused until the final comparison (change 3, decision 0021).
    may_run_test_seeds: bool = True
    # A road network on which this controller may use a forecast model that was not trained there. Set only by
    # the game, for its own junction, where the model was checked (decision 0027).
    forecast_also_on: NetworkSpec | None = None

    def __init__(self, config: ControllerConfig):
        self.config = config

    @classmethod
    def settings_of(cls, config: ControllerConfig) -> dict[str, float | str]:
        """The settings a run uses: those in the config, or the tuned ones. Raises ValueError if they do
        not fit. Controllers without settings accept none."""
        if config.settings:
            raise ValueError(f"controller {cls.name}: settings must be [], not {sorted(config.settings)}")
        return {}

    def reset(self, network: NetworkInfo) -> None:
        """Called once after the simulation starts and before the first decision."""
        self.network = network

    @abstractmethod
    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        """Return commands for this decision point; an empty list keeps the plan."""

    def report(self) -> dict | None:
        """What the controller says about its run (decision 0023), written to ``controller.json``; JSON
        values only. None: nothing to say."""
        return None


CONTROLLERS: dict[str, type[Controller]] = {}


def register(controller: type[Controller]) -> type[Controller]:
    """Class decorator: makes a controller available by its name, everywhere."""
    if not controller.name or controller.name in CONTROLLERS:
        raise ValueError(f"controller name {controller.name!r} is empty or taken")
    CONTROLLERS[controller.name] = controller
    return controller


@register
class FixedTimeController(Controller):
    """Fixed signals: 30 s of green for each direction, always the same."""

    # These are the static programs that netconvert compiled, unchanged.

    name = "fixed_time"

    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        return []


# Controllers of other packages. They name themselves under this entry point in their pyproject.toml, so
# this package does not depend on them.
PLUGINS = "traffic_simulation.controllers"


@lru_cache(maxsize=1)
def all_controllers() -> Mapping[str, type[Controller]]:
    """The controllers of this package and the installed ones of other packages."""
    found = dict(CONTROLLERS)
    for entry in entry_points(group=PLUGINS):
        if entry.name in found:
            raise ValueError(f"controller name {entry.name!r} is taken")
        found[entry.name] = entry.load()
    return MappingProxyType(found)


def controller_class(name: str) -> type[Controller]:
    # Built-in controllers never load the other packages, which takes a second.
    found = CONTROLLERS.get(name) or all_controllers().get(name)
    if found is None:
        raise ValueError(f"unknown controller type {name!r}; choose from {sorted(all_controllers())}")
    return found


def create_controller(config: ControllerConfig) -> Controller:
    return controller_class(config.type)(config)


def validate_commands(commands, snapshot: Snapshot, config: ControllerConfig) -> list[GreenDurationCommand]:
    """Reject unsafe or malformed commands before they are sent to SUMO."""
    commands = list(commands)
    seen = set()
    for command in commands:
        if not isinstance(command, GreenDurationCommand):
            raise ValueError(f"unsupported controller command {command!r}")
        signal = snapshot.signals.get(command.intersection_id)
        if signal is None:
            raise ValueError(f"unknown intersection {command.intersection_id!r}")
        if command.intersection_id in seen:
            raise ValueError(f"duplicate command for {command.intersection_id}")
        seen.add(command.intersection_id)
        if isinstance(command.remaining_s, bool) or not math.isfinite(command.remaining_s) or command.remaining_s < 0:
            raise ValueError(f"{command.intersection_id}: remaining_s must be a finite number >= 0")
        if not signal.is_green:
            raise ValueError(f"{command.intersection_id}: phase {signal.phase_index} ({signal.state}) is not green; "
                             "yellow and all-red phases cannot be changed")
        total = signal.time_in_phase_s + command.remaining_s
        if total < config.min_green_s - 1e-9 or total > config.max_green_s + 1e-9:
            raise ValueError(f"{command.intersection_id}: green would last {total:g} s, outside "
                             f"[{config.min_green_s:g}, {config.max_green_s:g}]")
    return commands


def controller_catalog() -> list[dict]:
    """Controllers for the browser's run form (ScenarioCatalog, decision 0008): every installed one,
    those of other packages included (decision 0023)."""
    return [{"controller_type": name, "description": (cls.__doc__ or name).strip().splitlines()[0]}
            for name, cls in sorted(all_controllers().items())]


def refuses_seed(name: str, seed: int) -> str | None:
    """Why a controller may not run this seed before the final comparison (change 3), or None."""
    if split_of(seed) == "test" and not controller_class(name).may_run_test_seeds:
        return f"seed {seed} is a test seed: {name} may not run it before the final comparison"
    return None


from . import baselines  # noqa: E402,F401  registers the other controllers; needs the classes above
