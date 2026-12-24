"""The recorder of the browser demo (plan step 29, decision 0028)."""
from __future__ import annotations

import pytest

from traffic_api import demo
from traffic_simulation.backend import binary
from traffic_simulation.compare import run_once
from traffic_simulation.scenario import load_scenario
from traffic_simulation.seeds import HeldOutSeedError


def sumo_available() -> bool:
    try:
        return bool(binary("sumo") and binary("netconvert"))
    except FileNotFoundError:
        return False


@pytest.mark.parametrize("seed", [9001, 1001, 42, 5001])
def test_only_tuning_seeds_are_recorded(seed):
    with pytest.raises(HeldOutSeedError):
        demo.record(load_scenario("varied", seed=seed))


def test_the_typical_seed_has_differences_closest_to_the_average():
    delays = {1: {"predictive": 10, "a": 12, "b": 20}, 2: {"predictive": 50, "a": 54, "b": 62}, 3: {"predictive": 10, "a": 16, "b": 24}}
    assert [seed for _, seed in demo.typical(delays)] == [2, 1, 3]     # averages -4 and -12
    runs = [{"seed": 7, "controller": name, "mean_delay_s": 1.5} for name in ("predictive", "webster", "reactive")]
    assert demo.delays_of(runs, ("predictive", "webster")) == {7: {"predictive": 1.5, "webster": 1.5}}


def test_less_precision_only_in_numbers():
    assert demo.rounded({"a": [1.26, 2.0, 3, None, "x"], "b": {"c": True}}) == {"a": [1.3, 2, 3, None, "x"], "b": {"c": True}}


def car(x, y, heading):
    return {"x_m": x, "y_m": y, "heading_deg": heading}


@pytest.mark.parametrize("cars, end", [
    ([], False),
    ([car(-60, -1.6, 90)], True),                               # somebody waits at red, nobody has green
    ([car(-60, -1.6, 90), car(-1.6, 40, 180)], False),          # but a car is close to the green
    ([car(-60, -1.6, 90), car(-1.6, 60, 180)], True),           # that one is still far away
    ([car(-60, -1.6, 90), car(1.6, 20, 0)], True),              # leaving the junction does not count
    ([car(-60, 1.6, 270)], False),                              # leaving, so nobody waits
])
def test_the_careful_rule(cars, end):
    frame = {"green_s": 10, "signals": {"north": "green", "south": "green", "east": "red", "west": "red"}, "cars": cars}
    assert demo.careful(frame) is end
    assert demo.careful(frame | {"green_s": None}) is False     # nothing to end while the light changes


@pytest.mark.skipif(not sumo_available(), reason="SUMO is not installed")
def test_a_recording_is_the_same_run_as_in_a_comparison():
    config = load_scenario("varied", seed=2002, controller_type="predictive", duration=301)
    recording = demo.record(config)                             # checks the contracts itself
    measured = run_once(config)
    assert recording["measured"] == {"mean_delay_s": round(measured["mean_delay_s"], 1), "vehicles": measured["vehicles"], "fallbacks": 0}
    times = [update["simulation_time_s"] for update in recording["updates"]]
    assert times == [*range(2, 301, 2), 301]                    # the last moment is always there
    assert recording["updates"][-1]["status"] == "completed"
    assert recording["kpis"]["window_s"] == 60 and recording["forecasts"]["traffic"] == "unseen"
    broken = recording | {"updates": recording["updates"][:-1]}
    with pytest.raises(ValueError, match="does not reach its end"):
        demo.check_recording(broken)
