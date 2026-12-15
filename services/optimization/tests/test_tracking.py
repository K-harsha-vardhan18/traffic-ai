"""The start of a prediction and the self-adjusting rate, from sensors only (decision 0019)."""
import math
import unittest

from traffic_optimization.queueing import Lane, LaneStart, Movement, Network, Parameters, load_parameters
from traffic_optimization.tracking import LaneTracker, RateSettings, RoadTracker, load_rate_settings, yielding_lanes
from traffic_simulation.sensors import LaneSensors, LaneSignal, QueueEstimate, SensorReport

SETTINGS = RateSettings(trust_after_s=20, fade_s=1e12, settled_after_s=5, min_vehicles=8)      # no fading


def reports(arrived=0, left=0, covered=0.0):
    speed = lambda count: 10.0 if count else None
    return LaneSensors(SensorReport(left, 0.0, speed(left)), SensorReport(arrived, covered, speed(arrived)))


def green(seconds):
    return LaneSignal("green", seconds)


RED = LaneSignal("red", 12)


class Rate(unittest.TestCase):
    def test_moves_towards_what_the_sensor_shows(self):
        tracker = LaneTracker(0.4, SETTINGS)
        tracker.add(5, reports(), RED, QueueEstimate(20, 20))
        rates = []
        for k in range(1, 200):
            tracker.add(5, reports(left=1), green(5 * k), QueueEstimate(20, 20))     # 0.2 cars per second
            rates.append(tracker.rate)
        self.assertEqual(rates[0], 0.4)                         # the first 5 s of a green are not used
        self.assertAlmostEqual(rates[1], (0.4 * 20 + 1) / 25)
        self.assertAlmostEqual(rates[4], 0.3)                   # after 20 s, as much weight as the starting value
        self.assertEqual(rates, sorted(rates, reverse=True))
        self.assertAlmostEqual(rates[-1], 0.2, delta=0.005)

    def test_ignores_times_that_say_nothing(self):
        for name, signal, vehicles in (("red", RED, 20), ("yellow", LaneSignal("yellow", 30), 20), ("no queue", green(40), 7),
                                       ("just green", green(9), 20)):
            with self.subTest(name):
                tracker = LaneTracker(0.4, SETTINGS)
                for _ in range(5):
                    tracker.add(5, reports(left=0), signal, QueueEstimate(vehicles, vehicles))
                self.assertEqual(tracker.rate, 0.4)

    def test_the_queue_at_the_beginning_of_the_interval_counts(self):
        tracker = LaneTracker(0.4, SETTINGS)
        tracker.add(5, reports(), green(20), QueueEstimate(8, 8))
        tracker.add(5, reports(left=3), green(25), QueueEstimate(5, 5))     # began with 8, so it is used
        used = tracker.rate
        self.assertGreater(used, 0.4)
        tracker.add(5, reports(left=0), green(30), QueueEstimate(5, 5))     # began with 5
        self.assertAlmostEqual(tracker.rate, used)

    def test_old_observations_fade(self):
        tracker = LaneTracker(0.4, RateSettings(20, 300, 5, 8))
        for k in range(1, 60):
            tracker.add(5, reports(left=1), green(5 * k), QueueEstimate(20, 20))
        low = tracker.rate
        for _ in range(60):                                     # 300 s of red
            tracker.add(5, reports(), RED, QueueEstimate(20, 20))
        cars, seconds = tracker._cars, tracker._seconds
        self.assertGreater(tracker.rate, low)
        for _ in range(60):
            tracker.add(5, reports(), RED, QueueEstimate(20, 20))
        self.assertAlmostEqual(tracker._cars, cars * math.exp(-1))
        self.assertAlmostEqual(tracker._seconds, seconds * math.exp(-1))
        for _ in range(1000):
            tracker.add(5, reports(), RED, QueueEstimate(20, 20))
        self.assertAlmostEqual(tracker.rate, 0.4, places=4)


class Start(unittest.TestCase):
    def test_what_a_prediction_starts_from(self):
        tracker = LaneTracker(0.4, SETTINGS)
        tracker.add(5, reports(arrived=2), RED, QueueEstimate(6, 4.5))
        self.assertEqual(tracker.latest, LaneStart(6, 4.5, (.4,) * 5, 0, 0, 0.4))
        tracker.add(5, reports(arrived=0, left=1), green(3), QueueEstimate(5, 3))
        self.assertEqual(tracker.latest, LaneStart(5, 3, (0,) * 5 + (.4,) * 5, 3, 1, 0.4))
        tracker.add(5, reports(arrived=1, left=2), green(8), QueueEstimate(4, 1))
        self.assertEqual((tracker.latest.green_s, tracker.latest.left_since_green), (8, 3))
        tracker.add(5, reports(), RED, QueueEstimate(4, 1))
        self.assertEqual((tracker.latest.green_s, tracker.latest.left_since_green), (0, 0))
        for _ in range(20):
            tracker.add(5, reports(arrived=1), RED, QueueEstimate(4, 1))
        self.assertEqual(tracker.latest.recent_arrivals, (.2,) * 60)

    def test_estimates_that_do_not_add_up_are_repaired(self):
        tracker = LaneTracker(0.4, SETTINGS)
        tracker.add(5, reports(), RED, QueueEstimate(2, 3.5))       # more queued than on the road
        self.assertEqual((tracker.latest.vehicles, tracker.latest.queue), (2, 2))
        tracker.add(5, reports(), RED, QueueEstimate(-1, 0))        # a missed car
        self.assertEqual((tracker.latest.vehicles, tracker.latest.queue), (0, 0))

    def test_cars_before_the_advance_sensor(self):
        tracker = LaneTracker(0.4, SETTINGS)
        tracker.add(5, reports(covered=49), RED, QueueEstimate(30, 28))
        self.assertEqual((tracker.latest.vehicles, tracker.latest.queue), (30, 28))
        tracker.add(5, reports(covered=100), RED, QueueEstimate(30, 28))
        for _ in range(12):                                         # remembered for 60 s: 15 m / 7.5 m = 2 cars
            self.assertEqual((tracker.latest.vehicles, tracker.latest.queue), (32, 30))
            tracker.add(5, reports(covered=0), RED, QueueEstimate(30, 28))
        self.assertEqual((tracker.latest.vehicles, tracker.latest.queue), (30, 28))


class Roads(unittest.TestCase):
    def test_lanes_start_with_the_right_rate(self):
        network = Network({name: Lane(name, "J1", 100, 80, tuple(Movement(i, share, None) for i, share in movements))
                           for name, movements in {"main": ((0, 1.0), (1, 0.0)), "side": ((2, .7), (3, .3)), "turn": ((4, 1.0),)}.items()})
        # Nobody on ``main`` uses the movement that gives way; ``turn`` has a green of its own.
        facts = {"J1": {"phases": [{"state": "Ggrrg"}, {"state": "rrrrG"}, {"state": "rrGgr"}]}}
        yielding = yielding_lanes(network, facts)
        self.assertEqual(yielding, {"main": False, "side": True, "turn": False})
        tracker = RoadTracker(network, yielding, Parameters(priority_rate=.5, yielding_rate=.2), SETTINGS)
        lanes = ("main", "side", "turn")
        tracker.add(5, dict.fromkeys(lanes, reports(arrived=1)), dict.fromkeys(lanes, RED), dict.fromkeys(lanes, QueueEstimate(3, 1)))
        start = tracker.start()
        self.assertEqual({name: start[name].rate for name in lanes}, {"main": .5, "side": .2, "turn": .5})
        self.assertEqual({start[name].vehicles for name in lanes}, {3})

    def test_fitted_values_are_loaded(self):
        p, r = load_parameters(), load_rate_settings()
        self.assertTrue(0 < p.yielding_rate < p.priority_rate < 1)
        self.assertGreater(r.trust_after_s, 0)


if __name__ == "__main__":
    unittest.main()
