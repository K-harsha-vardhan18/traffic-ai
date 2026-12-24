"""The committed recordings of the browser demo (decision 0028): typical examples next to the real results."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from traffic_api import demo
from traffic_simulation.seeds import split_of

ROOT = Path(__file__).resolve().parents[1]
INDEX = json.loads((demo.demo_directory() / "index.json").read_text(encoding="utf-8"))


def test_the_recordings_are_those_decided():
    decided = [(scenario, controller, seed) for scenario, (seed, controllers) in demo.RECORDINGS.items() for controller in controllers]
    assert [(r["run"]["scenario_id"], r["run"]["controller_type"], r["run"]["seed"]) for r in INDEX["runs"]] == decided
    assert {split_of(seed) for _, _, seed in decided} == {"tuning"}
    for scenario in demo.RECORDINGS:                            # the same cars for all controllers of a scenario
        assert len({r["vehicles"] for r in INDEX["runs"] if r["run"]["scenario_id"] == scenario}) == 1
    assert {r["fallbacks"] for r in INDEX["runs"]} == {0}


def test_the_averages_are_the_final_results():
    summary = json.loads((ROOT / "docs/results/step-28/summary.json").read_text(encoding="utf-8"))
    assert summary["final"] is True and len(summary["seeds"]) == 20
    assert INDEX["test_results"] == demo.averages(summary)
    assert {name: set(own) for name, own in INDEX["test_results"].items()} == {
        name: set(controllers) for name, (_, controllers) in demo.RECORDINGS.items()}


def test_the_verdicts_on_the_runs_page_are_those_of_the_report():
    results = json.loads((ROOT / "docs/results/step-28/summary.json").read_text(encoding="utf-8"))["results"]
    # If this changes, so must the sentences in apps/frontend/src/demo/words.ts.
    said = {"grid": {"actuated": "better", "fixed_time": "better"},
            "varied": {"actuated": "no clear difference", "fixed_time": "better"},
            "grid-jam": {"webster": "worse", "actuated": "no clear difference"}}
    for scenario, verdicts in said.items():
        against = results[scenario]["Krauss"]["subject_vs"]
        assert {name: against[name]["verdict"] for name in verdicts} == verdicts
    assert all(results["grid"]["Krauss"]["subject_vs"][name]["better_on_seeds"] == 20 for name in said["grid"])


@pytest.mark.parametrize("recorded", INDEX["runs"], ids=lambda r: demo.name(r["run"]))
def test_a_recording_is_valid(recorded):
    directory = demo.demo_directory() / demo.name(recorded["run"])
    updates = demo.read(directory / "updates.json.gz")
    assert [u["simulation_time_s"] for u in updates] == list(range(2, 3601, 2))
    # The recorder checked every update; here a sample, because all of them take minutes.
    demo.check_recording({"run": recorded["run"], "updates": updates[::100] + updates[-1:],
                          "kpis": demo.read(directory / "kpis.json.gz"), "forecasts": demo.read(directory / "forecasts.json.gz")})


def test_the_round_is_valid_and_typical():
    recorded = demo.read(demo.demo_directory() / "round.json.gz")
    game, replay = recorded["round"], recorded["replay"]
    assert (game["round_number"], game["status"], game["forecast_model"]) == (demo.ROUND, "completed", "arrivals-2")
    for side in ("player", "ai"):
        assert [frame["time_s"] for frame in replay[side]] == list(range(181))
        assert round(replay[side][-1]["delay_s"][side]) == game["result"][side]["total_delay_s"]
