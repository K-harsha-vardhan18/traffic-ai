"""Live forecasts and the report that compares them with reality (decision 0018, plan step 20)."""
import copy
from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from traffic_forecasting.features import FeatureBuilder
from traffic_forecasting.live import (
    ForecastsUnavailable, LiveForecaster, check_report, check_run, create, forecast_validator, report_validator,
    traffic_kind)
from traffic_forecasting.model import HORIZONS_S, load
from traffic_simulation.network import NetworkSpec
from traffic_simulation.scenario import load_scenario
from traffic_simulation.sensors import LaneSensors, LaneSignal, SensorReport

RUN = "00000000-0000-4000-8000-000000000001"
FACTS = {"W_J1_0": {"intersection_id": "J1", "length_m": 280.0, "fed_by": []},
         "J1_J2_0": {"intersection_id": "J2", "length_m": 280.0, "fed_by": [{"lane_id": "W_J1_0", "movement": "straight"}]}}
LANES = sorted(FACTS)
MODEL = load()


def arrivals(intervals: int, seed=1) -> np.ndarray:
    """Vehicles per interval and lane, in the order of LANES."""
    return np.random.default_rng(seed).integers(0, 4, (intervals, len(LANES)))


def interval(k: int, counts) -> tuple[float, dict, dict]:
    """The reports of interval ``k`` (0 = the first)."""
    reports, signals = {}, {}
    for lane, count in zip(LANES, counts):
        count = int(count)
        reports[lane] = LaneSensors(stop=SensorReport(0, 0.0, None),
                                    advance=SensorReport(count, 5.0 * count, 10.0 if count else None))
        signals[lane] = LaneSignal("green" if (k // 6) % 2 else "red", 5.0 * (k % 6 + 1))
    return 5.0 * (k + 1), reports, signals


def feed(counts, emit=lambda m: None, **options) -> LiveForecaster:
    forecaster = LiveForecaster(RUN, FACTS, options.get("model", MODEL), "unseen", emit)
    for k, row in enumerate(counts):
        forecaster.add(*interval(k, row))
    return forecaster


class Forecasting(unittest.TestCase):
    def test_every_lane_and_horizon_gets_a_valid_message_every_5_s_after_the_first_minute(self):
        sent = []
        forecaster = feed(arrivals(20), sent.append)
        check = forecast_validator()
        for message in sent:
            check(message)
        expected = [(5.0 * n, lane, horizon) for n in range(12, 21) for lane in LANES for horizon in HORIZONS_S]
        self.assertEqual([(m["issued_at_simulation_time_s"], m["lane_id"], m["horizon_s"]) for m in sent], expected)
        self.assertEqual(len({m["forecast_id"] for m in sent}), len(sent))
        np.testing.assert_array_equal(forecaster.latest.expected.ravel(), [m["expected_vehicles"] for m in sent[-8:]])

    def test_forecasts_are_those_of_the_model_on_the_features(self):
        sent, counts = [], arrivals(40)
        feed(counts, sent.append)
        builder = FeatureBuilder(FACTS)
        for k, row in enumerate(counts):
            builder.add(*interval(k, row))
            if builder.ready:
                p = MODEL.predict(builder.features())
                now = [m for m in sent if m["issued_at_simulation_time_s"] == 5.0 * (k + 1)]
                for name in ("expected", "low", "high"):
                    self.assertEqual([m[f"{name}_vehicles"] for m in now], getattr(p, name).ravel().tolist())

    def test_the_future_does_not_change_earlier_forecasts(self):
        counts, changed = arrivals(60), arrivals(60)
        changed[40:] = 9
        first, second = [], []
        feed(counts, first.append)
        feed(changed, second.append)
        before = lambda sent: [m for m in sent if m["issued_at_simulation_time_s"] <= 200]
        self.assertGreater(len(before(first)), 0)
        self.assertEqual(before(first), before(second))
        self.assertNotEqual(first, second)

    def test_after_step_uses_each_interval_once(self):
        sent, forecaster = [], LiveForecaster(RUN, FACTS, MODEL, "unseen")
        forecaster.emit = sent.append
        counts, sensors = arrivals(13), SimpleNamespace(time_s=None, reports={}, signals={})
        runner = SimpleNamespace(sensors=sensors)
        forecaster.after_step(runner, "data", "signals", "rows")       # before the first interval ends
        for k, row in enumerate(counts):
            sensors.time_s, sensors.reports, sensors.signals = interval(k, row)
            for _ in range(5):                                          # five steps per interval
                forecaster.after_step(runner)
        self.assertEqual({m["issued_at_simulation_time_s"] for m in sent}, {60.0, 65.0})
        self.assertEqual(len(sent), 2 * len(LANES) * len(HORIZONS_S))


class Report(unittest.TestCase):
    def test_real_numbers_and_scores_by_hand(self):
        """Recomputed with plain loops from the counts and the messages."""
        sent, counts = [], arrivals(80)
        report = feed(counts, sent.append).report()
        report_validator()(report)
        self.assertEqual((report["run_id"], report["simulation_time_s"], report["range_percent"], report["traffic"]),
                         (RUN, 400, 80, "unseen"))
        self.assertEqual(report["issued_at_s"], [5.0 * n for n in range(12, 81)])
        self.assertEqual([h["horizon_s"] for h in report["horizons"]], list(HORIZONS_S))
        for entry in report["horizons"]:
            ahead, errors, simple, last, bias, inside, total = entry["horizon_s"] // 5, [], [], [], [], [], []
            for lane in entry["lanes"]:
                column = counts[:, LANES.index(lane["lane_id"])].tolist()
                messages = [m for m in sent if (m["lane_id"], m["horizon_s"]) == (lane["lane_id"], entry["horizon_s"])]
                self.assertEqual(lane["intersection_id"], FACTS[lane["lane_id"]]["intersection_id"])
                for i, (n, message) in enumerate(zip(range(12, 81), messages, strict=True)):
                    for name in ("expected", "low", "high"):
                        self.assertAlmostEqual(lane[name][i], message[f"{name}_vehicles"], delta=0.00501)
                    if n + ahead > 80:
                        self.assertIsNone(lane["actual"][i])
                        continue
                    real = sum(column[n:n + ahead])
                    self.assertEqual(lane["actual"][i], real)
                    errors.append(abs(message["expected_vehicles"] - real))
                    bias.append(message["expected_vehicles"] - real)
                    inside.append(message["low_vehicles"] <= real <= message["high_vehicles"])
                    seen = column[max(0, n - 60):n]
                    simple.append(abs(sum(seen) / len(seen) * ahead - real))
                    last.append(abs(sum(column[n - ahead:n]) - real))
                    total.append(real)
            mean, scores = lambda values: sum(values) / len(values), entry["scores"]
            self.assertEqual(scores["forecasts"], len(errors))
            for name, values in {"model_error": errors, "average_5min_error": simple, "last_period_error": last,
                                 "bias": bias, "mean_arrivals": total}.items():
                self.assertAlmostEqual(scores[name], mean(values), delta=0.00501, msg=name)
            self.assertAlmostEqual(scores["inside_range_percent"], 100 * mean(inside), delta=0.0501)

    def test_one_horizon(self):
        forecaster = feed(arrivals(30))
        everything = forecaster.report()
        for k, horizon in enumerate(HORIZONS_S):
            self.assertEqual(forecaster.report(horizon), everything | {"horizons": [everything["horizons"][k]]})

    def test_before_the_first_forecast_and_before_the_first_check(self):
        check = report_validator()
        for intervals, forecasts in ((0, 0), (11, 0), (12, 1), (14, 3)):
            report = feed(arrivals(intervals)).report()
            check(report)
            self.assertEqual((report["simulation_time_s"], len(report["issued_at_s"])), (5 * intervals, forecasts))
            self.assertTrue(all(entry["scores"] is None for entry in report["horizons"]))
        scores = [entry["scores"] for entry in feed(arrivals(15)).report()["horizons"]]
        self.assertEqual((scores[0]["forecasts"], scores[1:]), (len(LANES), [None] * 3))

    def test_broken_reports_are_refused(self):
        good = feed(arrivals(30)).report()
        check_report(good)

        def broken(change):
            report = copy.deepcopy(good)
            change(report, report["horizons"][0], report["horizons"][0]["lanes"][0])
            return report

        def swap(report, entry, lane): lane["low"][0], lane["high"][0] = lane["high"][0] + 1, lane["low"][0]
        def shorter(report, entry, lane): lane["expected"].pop()
        def too_early(report, entry, lane): lane["actual"][-1] = 3
        def missing(report, entry, lane): lane["actual"][0] = None
        def backwards(report, entry, lane): report["issued_at_s"][1] = 1
        def repeated(report, entry, lane): report["horizons"].append(entry)
        def no_scores(report, entry, lane): entry["scores"] = None
        for change in (swap, shorter, too_early, missing, backwards, repeated, no_scores):
            with self.subTest(change.__name__), self.assertRaises(ValueError):
                check_report(broken(change))


class WhichRuns(unittest.TestCase):
    def test_test_seeds_get_no_forecasts(self):
        for seed in (9001, 9020):
            for scenario in ("varied", "medium"):
                with self.assertRaisesRegex(ForecastsUnavailable, "test seed"):
                    check_run(load_scenario(scenario, seed=seed), MODEL)
        for seed in (42, 1001, 2001, 9000, 9021):
            check_run(load_scenario("varied", seed=seed), MODEL)

    def test_another_network_or_reporting_interval(self):
        config = load_scenario("varied")
        with self.assertRaisesRegex(ForecastsUnavailable, "road network grid-3x4"):
            check_run(replace(config, network=NetworkSpec(id="grid-3x4", rows=3, columns=4)), MODEL)
        with self.assertRaisesRegex(ForecastsUnavailable, "every 5 s"):
            check_run(SimpleNamespace(seed=42, step_length=2, network=config.network), MODEL)
        check_run(load_scenario("medium", step_length=0.5), MODEL)

    def test_kind_of_traffic(self):
        kind = lambda scenario, seed: traffic_kind(load_scenario(scenario, seed=seed), MODEL)
        self.assertEqual([kind("varied", 42), kind("varied", 2001), kind("varied", 1001), kind("medium", 1001), kind("low", 42)],
                         ["unseen", "unseen", "training", "other", "other"])

    def test_create(self):
        forecaster = create(load_scenario("medium", seed=7), RUN, {"lanes": FACTS})
        self.assertEqual((forecaster.traffic, forecaster.model.version), ("other", MODEL.version))
        with self.assertRaises(ForecastsUnavailable):
            create(load_scenario("medium", seed=9001), RUN, {"lanes": FACTS})


if __name__ == "__main__":
    unittest.main()
