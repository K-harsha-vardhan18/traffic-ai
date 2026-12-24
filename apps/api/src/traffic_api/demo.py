"""The recordings of the browser demo (plan step 29, decision 0028).

    python -m traffic_api.demo record                       # all runs and the round, into apps/frontend/demo
    python -m traffic_api.demo pick <comparison.json>       # how the seeds below were chosen
    python -m traffic_api.demo pick-round                   # how ROUND was chosen (40 rounds)

A recording has what the API would answer for that run: SimulationUpdate, TrafficKpis and ForecastReport, with
less precision and one update every 2 simulated seconds. The same seeds give the same files. Only tuning seeds:
the test seeds are used up, and a recording is an example, never a result.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from pathlib import Path
from statistics import mean
import sys
import tempfile
from typing import Any, Iterable, Mapping, Sequence
from uuid import NAMESPACE_URL, uuid5

from traffic_forecasting.live import create as create_forecaster, report_validator
from traffic_simulation.backend import TraCIBackend
from traffic_simulation.compare import trip_statistics
from traffic_simulation.game import ROUND_S, SIDES, Game, PressRefused
from traffic_simulation.kpis import KpiCollector, kpi_validator
from traffic_simulation.live import LiveUpdates, check_update
from traffic_simulation.observations import contract_validator, repository_root
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import Config, load_scenario
from traffic_simulation.seeds import HeldOutSeedError, split_of

# Three controllers on the same cars. The seed is the tuning seed that `pick` puts first.
RECORDINGS: dict[str, tuple[int, tuple[str, str, str]]] = {
    "grid": (2008, ("predictive", "actuated", "fixed_time")),
    "varied": (2001, ("predictive", "actuated", "fixed_time")),
    "grid-jam": (2010, ("predictive", "webster", "actuated")),
}
ROUND = 37                      # the round of "Beat the AI" that `pick-round` puts first
EVERY_S = 2                     # a yellow lasts 3 s, so every one is seen
KPI_WINDOW_S = 60               # as in API runs
NEAR_M = 40                     # the careful rule: cars this close to the stop line keep their green
STOP_LINE_M = 7.2


def demo_directory() -> Path:
    return repository_root() / "apps/frontend/demo"


def rounded(value: Any, digits: int = 1) -> Any:
    """Less precision in every number: half the size, and the pages show no more."""
    if isinstance(value, float):
        value = round(value, digits)
        return int(value) if value.is_integer() else value
    if isinstance(value, dict):
        return {key: rounded(item, digits) for key, item in value.items()}
    return [rounded(item, digits) for item in value] if isinstance(value, list) else value


def write(path: Path, document: Any) -> None:
    """Compressed JSON without a date in it, so the same recording gives the same file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(document, separators=(",", ":"), allow_nan=False).encode(), 9, mtime=0))


def read(path: Path) -> Any:
    return json.loads(gzip.decompress(path.read_bytes()))


# ---------------------------------------------------------------- one run

def record(config: Config) -> dict[str, Any]:
    """Simulates a run and returns ``run``, ``measured``, ``updates``, ``kpis`` and ``forecasts``, all checked."""
    if split_of(config.seed) != "tuning":
        raise HeldOutSeedError(f"seed {config.seed}: recordings are made with tuning seeds only")
    run_id = str(uuid5(NAMESPACE_URL, f"traffic-ai:demo:{config.scenario_id}:{config.controller.type}:{config.seed}"))
    updates: list[dict[str, Any]] = []
    live = LiveUpdates(run_id, updates.append)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        backend = TraCIBackend(directory, tripinfo_output=True, unfinished_trips=True)
        runner = Runner(config, backend, lambda row: None, run_id=run_id)
        try:
            runner.start()
            kpis = KpiCollector(backend.lanes, config.step_length, window_s=KPI_WINDOW_S)
            forecaster = create_forecaster(config, run_id, backend.metadata)
            runner.after_step = lambda *step: (live.after_step(*step), kpis.after_step(*step), forecaster.after_step(*step))
            while runner.state == "running":
                runner.step()
        finally:
            runner.stop()
        trips = trip_statistics(Path(directory) / "tripinfo.xml")
    forecasts = forecaster.report()
    for horizon in forecasts["horizons"]:
        for lane in horizon["lanes"]:
            lane.update({key: rounded(lane[key]) for key in ("expected", "low", "high")})
    result = {
        "run": {"schema_version": "1.2.0", "run_id": run_id, "scenario_id": config.scenario_id, "controller_type": config.controller.type,
                "seed": config.seed, "duration_s": config.duration, "step_length_s": config.step_length, "status": runner.state},
        "measured": {"mean_delay_s": round(trips["mean_delay_s"], 1), "vehicles": trips["vehicles"],
                     "fallbacks": (runner.controller.report() or {}).get("fallbacks", 0)},
        "updates": [rounded(u) for u in updates if u["simulation_time_s"] % EVERY_S == 0 or u is updates[-1]],
        "kpis": kpis.document(run_id), "forecasts": forecasts}
    check_recording(result)
    return result


def check_recording(recording: Mapping[str, Any]) -> None:
    """The shared contracts and what the player relies on; raises on the first problem."""
    run, updates = recording["run"], recording["updates"]
    contract_validator("SimulationRun", lambda document: None)(run)
    check = contract_validator("SimulationUpdate", check_update)
    for update in updates:
        check(update)
    kpi_validator()(recording["kpis"])
    report_validator()(recording["forecasts"])
    if run["status"] != "completed" or updates[-1]["status"] != "completed" or updates[-1]["simulation_time_s"] != run["duration_s"]:
        raise ValueError(f"{run['scenario_id']}, {run['controller_type']}: the recording does not reach its end")
    times = [update["simulation_time_s"] for update in updates]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("the updates are not in order")
    if {run["run_id"]} != {update["run_id"] for update in updates} | {recording["kpis"]["run_id"], recording["forecasts"]["run_id"]}:
        raise ValueError("the files belong to different runs")


def name(run: Mapping[str, Any]) -> str:
    return f"{run['scenario_id']}-{run['controller_type']}"


def _record_into(job: tuple[Config, Path]) -> dict[str, Any]:
    config, directory = job
    recording = record(config)
    for kind in ("updates", "kpis", "forecasts"):
        write(directory / name(recording["run"]) / f"{kind}.json.gz", recording[kind])
    return {"run": recording["run"], **recording["measured"]}


# ---------------------------------------------------------------- one round of the game

def careful(frame: Mapping[str, Any]) -> bool:
    """Would the careful rule end this green now? It does once no car near the stop line has green and somebody waits
    at red. It sees the cars, like a player who never looks away (decision 0027)."""
    if frame["green_s"] is None:
        return False
    towards = {"north": 180, "east": 270, "south": 0, "west": 90}
    near = waiting = False
    for car in frame["cars"]:
        for road, heading in towards.items():
            place = {"north": car["y_m"], "south": -car["y_m"], "east": car["x_m"], "west": -car["x_m"]}[road]
            if place < STOP_LINE_M or abs((car["heading_deg"] - heading + 180) % 360 - 180) > 45:
                continue
            if frame["signals"][road] == "green":
                near |= place <= STOP_LINE_M + NEAR_M
            else:
                waiting = True
    return waiting and not near


def play_round(number: int) -> dict[str, Any]:
    """A GameRound and the GameReplay of the careful rule against the AI, both checked."""
    game_id = str(uuid5(NAMESPACE_URL, f"traffic-ai:demo:game:{number}"))
    frames: dict[str, list[dict[str, Any]]] = {side: [] for side in SIDES}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        game = Game(number, Path(directory))
        try:
            latest, wished = game.start(), False
            while True:
                for side, frame in latest.items():
                    frames[side].append({"schema_version": "1.0.0", "game_id": game_id, "sequence": len(frames[side]),
                                         "status": "completed" if game.over else "running" if frames[side] else "ready", **frame})
                if game.over:
                    break
                wish = careful(latest["player"])
                if wish and wished:                 # a second of reaction time
                    try:
                        game.end_green()
                    except PressRefused:
                        pass
                wished = wish
                latest = game.step()
            document = {"schema_version": "1.0.0", "game_id": game_id, "round_number": number, "speed": 1, "duration_s": ROUND_S,
                        "status": "completed", "forecast_model": game.forecast_model, "result": game.result()}
        finally:
            game.close()
    contract_validator("GameRound", lambda round_: None)(document)
    check = contract_validator("GameUpdate", lambda update: None)
    for side in SIDES:
        for frame in frames[side]:
            check(frame)
    return {"round": document, "replay": frames}


# ---------------------------------------------------------------- choosing typical examples

def typical(delays: Mapping[int, Mapping[str, float]], first: str = "predictive") -> list[tuple[float, int]]:
    """Seeds, the most typical first: how far the differences between ``first`` and each other controller are from
    their averages over all seeds, added up."""
    others = sorted(set(next(iter(delays.values()))) - {first})
    average = {other: mean(own[first] - own[other] for own in delays.values()) for other in others}
    return sorted((round(sum(abs(own[first] - own[other] - average[other]) for other in others), 2), seed) for seed, own in delays.items())


def delays_of(runs: Iterable[Mapping[str, Any]], controllers: Sequence[str]) -> dict[int, dict[str, float]]:
    """Seed -> controller -> average delay, from the ``runs`` of a comparison.json."""
    delays: dict[int, dict[str, float]] = {}
    for run in runs:
        if run["controller"] in controllers:
            delays.setdefault(run["seed"], {})[run["controller"]] = run["mean_delay_s"]
    return delays


# ---------------------------------------------------------------- everything

def averages(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Average delay on the test seeds (step 28, Krauss) of the recorded controllers, from its summary.json."""
    return {scenario: {row["controller"]: {"mean_delay_s": row["mean_delay_s"], "interval_s": row["mean_delay_interval_s"]}
                       for row in summary["results"][scenario]["Krauss"]["rows"] if row["controller"] in controllers}
            for scenario, (_, controllers) in RECORDINGS.items()}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_api.demo", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    all_ = commands.add_parser("record")
    all_.add_argument("--output", type=Path, default=None, help="default: apps/frontend/demo")
    all_.add_argument("--workers", type=int, default=9)
    pick = commands.add_parser("pick")
    pick.add_argument("comparison", type=Path)
    rounds = commands.add_parser("pick-round")
    rounds.add_argument("--workers", type=int, default=8)
    args = parser.parse_args(argv)

    if args.command == "pick":
        document = json.loads(args.comparison.read_text(encoding="utf-8"))
        scenario = document["scenario_id"]
        for distance, seed in typical(delays_of(document["runs"], RECORDINGS[scenario][1])):
            print(f"{seed}: {distance:.2f} s from the average differences")
        return 0
    if args.command == "pick-round":
        with ProcessPoolExecutor(args.workers) as pool:
            results = [one["round"] for one in pool.map(play_round, range(1, 41))]
        delays = {r["round_number"]: {side: r["result"][side]["total_delay_s"] for side in SIDES} for r in results}
        print(f"rule {mean(d['player'] for d in delays.values()):.0f} s, AI {mean(d['ai'] for d in delays.values()):.0f} s; "
              f"the rule wins {sum(r['result']['winner'] == 'player' for r in results)} of {len(results)}")
        for distance, number in typical(delays, "ai")[:5]:
            print(f"round {number}: {distance:.0f} s from the average difference, {delays[number]}")
        return 0

    directory = args.output or demo_directory()
    configs = [load_scenario(scenario, seed=seed, controller_type=controller)
               for scenario, (seed, controllers) in RECORDINGS.items() for controller in controllers]
    with ProcessPoolExecutor(args.workers) as pool:
        game = pool.submit(play_round, ROUND)
        runs = []
        for one in pool.map(_record_into, [(config, directory) for config in configs]):
            print(name(one["run"]), one["mean_delay_s"], "s,", one["vehicles"], "vehicles,", one["fallbacks"], "fallbacks", file=sys.stderr, flush=True)
            runs.append(one)
        write(directory / "round.json.gz", game.result())
    summary = json.loads((repository_root() / "docs/results/step-28/summary.json").read_text(encoding="utf-8"))
    (directory / "index.json").write_text(json.dumps({"runs": runs, "test_results": averages(summary)}, indent=1) + "\n",
                                          encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
