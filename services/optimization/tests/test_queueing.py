"""The queueing model (decision 0019, plan step 21): conservation, boundaries, hand-worked cases."""
from dataclasses import replace
import random
import unittest

from traffic_optimization.queueing import (
    Lane, LaneStart, Movement, Network, Parameters, QueueModel, discharge, per_second)

# Round numbers, so that the expected values below can be worked out by hand.
P = Parameters(drive_speed_mps=10, start_delay_s=2, priority_rate=0.5, yielding_rate=0.125, yellow_rate=0.25,
               jam_spacing_m=10, blocking_spacing_m=10, crossing_s=3)


def lane(name, junction, movements, length=100.0):
    return Lane(name, junction, length, length, tuple(Movement(*m) for m in movements))


def network(*lanes):
    return Network({item.id: item for item in lanes})


def single(movements=((0, 1.0, None),), length=100.0):
    """One road A that ends at J1."""
    return network(lane("A", "J1", movements, length))


def waiting(cars, **other):
    return LaneStart(vehicles=cars, queue=cars, **other)


def run(net, start, plan, arrivals, seconds, parameters=P):
    return QueueModel(net, parameters).predict(start, plan, arrivals, seconds)


class HandWorked(unittest.TestCase):
    def test_start_delay_then_a_steady_rate(self):
        a = run(single(), {"A": waiting(3)}, {"J1": [("G", 10)]}, {"A": [0] * 10}, 10).lanes["A"]
        self.assertEqual(a.departures, [0, 0, 0, .5, .5, .5, .5, .5, .5, 0, 0])
        self.assertEqual(a.waiting, [3, 3, 3, 2.5, 2, 1.5, 1, .5, 0, 0, 0])
        self.assertEqual(a.vehicles, a.waiting)

    def test_head_start_before_the_first_car_that_gives_way(self):
        # A quarter gives way: 3 others are expected before it. A third of that is 1 car at the full rate.
        shared, plan = single(((0, .75, None), (1, .25, None))), {"J1": [("Gg", 7)]}
        for head_start, expected in ((1.0, [0, 0, .5, .5, .5, .5, .5]), (1 / 3, [0, 0, .5, .5, .125, .125, .125]), (0.0, [0, 0] + [.125] * 5)):
            a = run(shared, {"A": waiting(9)}, plan, {"A": [0] * 7}, 7, replace(P, head_start=head_start)).lanes["A"]
            self.assertTrue(all(abs(x - y) < 1e-9 for x, y in zip(a.departures[1:], expected)), a.departures)
            self.assertEqual(discharge(shared.lanes["A"], "Gg", 7, replace(P, head_start=head_start)), a.departures[1:])

    def test_red_yellow_and_a_new_green(self):
        plan = {"J1": [("r", 2), ("G", 4), ("y", 2), ("r", 1), ("G", 3)]}
        a = run(single(), {"A": waiting(5)}, plan, {"A": [0] * 12}, 12).lanes["A"]
        self.assertEqual(a.departures[1:], [0, 0, 0, 0, .5, .5, .25, .25, 0, 0, 0, .5])

    def test_a_green_that_began_before_now_goes_on(self):
        a = run(single(), {"A": waiting(5, green_s=1)}, {"J1": [("G", 3)]}, {"A": [0] * 3}, 3).lanes["A"]
        self.assertEqual(a.departures[1:], [0, .5, .5])

    def test_cars_need_time_to_reach_the_queue(self):
        # 100 m at 10 m/s: 10 s to the stop line, or 8 s to the back of two waiting cars.
        a = run(single(), {"A": LaneStart()}, {"J1": [("G", 14)]}, {"A": [1] + [0] * 13}, 14).lanes["A"]
        self.assertEqual((a.vehicles[1], a.waiting[10], a.waiting[11]), (1, 0, .5))     # half of it left at once
        self.assertEqual(sum(a.departures), 1)
        a = run(single(), {"A": waiting(2)}, {"J1": [("r", 10)]}, {"A": [1] + [0] * 9}, 10).lanes["A"]
        self.assertEqual((a.waiting[8], a.waiting[9], a.vehicles[1]), (2, 3, 3))

    def test_cars_already_driving_at_the_start(self):
        # Three cars on the road: one queued, two that passed the sensor 4 s ago, 9 s from its back.
        start = LaneStart(3, 1, recent_arrivals=(0, 0, 0, 0, 2) + (0,) * 20)
        a = run(single(), {"A": start}, {"J1": [("r", 8)]}, {"A": [0] * 8}, 8).lanes["A"]
        self.assertEqual((a.waiting[0], a.waiting[4], a.waiting[5]), (1, 1, 3))
        # Nothing known about recent arrivals: every car on the road counts as waiting.
        a = run(single(), {"A": LaneStart(3, 1)}, {"J1": [("r", 1)]}, {"A": [0]}, 1).lanes["A"]
        self.assertEqual(a.waiting, [3, 3])

    def test_left_turns_on_a_shared_lane(self):
        # A third must give way: (1 - 1/3) / (1/3) = 2 cars get through first, then the slow rate.
        shared = single(((0, 2 / 3, None), (1, 1 / 3, None)))
        a = run(shared, {"A": waiting(9)}, {"J1": [("Gg", 9)]}, {"A": [0] * 9}, 9).lanes["A"]
        for got, expected in zip(a.departures[1:], [0, 0, .5, .5, .5, .5, .125, .125, .125], strict=True):
            self.assertAlmostEqual(got, expected)
        # A movement nobody uses holds nobody up.
        unused = single(((0, 1.0, None), (1, 0.0, None)))
        a = run(unused, {"A": waiting(9)}, {"J1": [("Gg", 9)]}, {"A": [0] * 9}, 9).lanes["A"]
        self.assertEqual(sum(a.departures), 3.5)

    def test_a_red_movement_on_a_shared_lane_stops_it(self):
        shared = single(((0, 0.5, None), (1, 0.5, None)))      # one car gets through on average
        a = run(shared, {"A": waiting(9)}, {"J1": [("Gr", 20)]}, {"A": [0] * 20}, 20).lanes["A"]
        self.assertAlmostEqual(sum(a.departures), 1)

    def test_turn_lane_with_three_and_four_phases(self):
        # Road A with a lane for straight on (signal 0) and one for left (signal 1), and a side road B (2).
        net = network(lane("A_0", "J1", [(0, 1.0, None)]), lane("A_1", "J1", [(1, 1.0, None)]), lane("B", "J1", [(2, 1.0, None)]))
        start = {"A_0": waiting(10), "A_1": waiting(4), "B": waiting(10)}
        none = {name: [0] * 40 for name in start}
        three = run(net, start, {"J1": [("Grr", 10), ("rGr", 6), ("rrG", 10)]}, none, 26)
        self.assertEqual({k: sum(v.departures) for k, v in three.lanes.items()}, {"A_0": 4, "A_1": 2, "B": 4})
        # Left turns may also go during the first phase, if they give way; then they also get a fourth one.
        four = run(net, start, {"J1": [("Ggr", 10), ("rGr", 4), ("rrG", 10), ("rGr", 4)]}, none, 28)
        # 8 s at 0.125, then 4 s at 0.5 without a new start delay, then 2 s at 0.5.
        self.assertEqual({k: sum(v.departures) for k, v in four.lanes.items()}, {"A_0": 4, "A_1": 4, "B": 4})
        self.assertEqual(four.lanes["A_1"].waiting[-1], 0)

    def test_a_measured_rate_replaces_the_starting_value(self):
        a = run(single(), {"A": waiting(5, rate=0.25)}, {"J1": [("G", 4)]}, {"A": [0] * 4}, 4).lanes["A"]
        self.assertEqual(a.departures[1:], [0, 0, .25, .25])
        shared = single(((0, 0.5, None), (1, 0.5, None)))
        a = run(shared, {"A": waiting(5, rate=0.25, left_since_green=1, green_s=9)}, {"J1": [("Gg", 2)]}, {"A": [0] * 2}, 2).lanes["A"]
        self.assertEqual(a.departures[1:], [.25, .25])

    def test_delay_counts_waiting_cars(self):
        result = run(single(), {"A": waiting(2)}, {"J1": [("G", 6)]}, {"A": [0] * 6}, 6)
        self.assertEqual(result.delay_s, 2 + 2 + 1.5 + 1 + .5 + 0)


class Boundaries(unittest.TestCase):
    def test_an_empty_road_stays_empty(self):
        for state in "rGgy":
            result = run(single(), {"A": LaneStart()}, {"J1": [(state, 30)]}, {"A": [0] * 30}, 30)
            self.assertEqual((set(result.lanes["A"].vehicles), result.delay_s), ({0}, 0))

    def test_always_red_fills_the_road_and_then_the_outside(self):
        a = run(single(), {"A": LaneStart()}, {"J1": [("r", 60)]}, {"A": [0.5] * 60}, 60).lanes["A"]
        self.assertEqual(sum(a.departures), 0)
        self.assertEqual((a.vehicles[20], a.outside[20]), (10, 0))          # full: 100 m / 10 m
        self.assertEqual((a.vehicles[60], a.outside[60]), (10, 20))
        self.assertEqual(a.waiting[60], 10)

    def test_always_green_serves_everyone_below_capacity(self):
        a = run(single(), {"A": LaneStart()}, {"J1": [("G", 200)]}, {"A": [0.25] * 200}, 200).lanes["A"]
        self.assertEqual(max(a.waiting), 0)                                 # nobody ever waits
        self.assertAlmostEqual(a.vehicles[-1], 10 * 0.25)                   # only those still driving

    def test_cars_outside_enter_as_soon_as_there_is_room(self):
        a = run(single(), {"A": waiting(10)}, {"J1": [("r", 4), ("G", 16)]}, {"A": [1] * 4 + [0] * 16}, 20).lanes["A"]
        self.assertEqual((a.outside[4], a.vehicles[4]), (4, 10))
        self.assertEqual((a.outside[-1], max(a.vehicles)), (0, 10))

    def test_a_road_that_starts_overfull_keeps_its_cars(self):
        a = run(single(), {"A": waiting(13)}, {"J1": [("r", 5)]}, {"A": [1] * 5}, 5).lanes["A"]
        self.assertEqual((a.vehicles, a.outside[-1]), ([13] * 6, 5))

    def test_a_full_exit_stops_its_feeder_and_releases_it(self):
        net = network(lane("A", "J1", [(0, 1.0, "B")]), lane("B", "J2", [(0, 1.0, None)]))
        start = {"A": waiting(8), "B": waiting(10)}
        result = run(net, start, {"J1": [("G", 40)], "J2": [("r", 10), ("G", 30)]}, {"A": [0] * 40}, 40)
        a, b = result.lanes["A"], result.lanes["B"]
        self.assertEqual(sum(a.departures[:13]), 0)                 # B is full until its own green starts
        self.assertGreater(a.departures[14], 0)
        self.assertEqual(a.blocked_s, 11)                           # seconds 3 to 13: B has its own start delay
        self.assertLessEqual(max(v + t for v, t in zip(b.vehicles, result.in_transit)), 10)
        self.assertGreater(sum(a.departures), 7)

    def test_one_blocked_movement_holds_up_a_shared_lane(self):
        net = network(lane("A", "J1", [(0, 0.5, "B"), (1, 0.5, None)]), lane("B", "J2", [(0, 1.0, None)]))
        result = run(net, {"A": waiting(5), "B": waiting(10)}, {"J1": [("GG", 20)], "J2": [("r", 20)]}, {"A": [0] * 20}, 20)
        self.assertEqual(sum(result.lanes["A"].departures), 0)

    def test_two_feeders_share_the_last_places(self):
        net = network(lane("A", "J1", [(0, 1.0, "C")]), lane("B", "J1", [(1, 1.0, "C")]), lane("C", "J2", [(0, 1.0, None)]))
        result = run(net, {"A": waiting(5), "B": waiting(5), "C": waiting(9)}, {"J1": [("GG", 20)], "J2": [("r", 20)]},
                     {"A": [0] * 20, "B": [0] * 20}, 20)
        self.assertEqual([sum(result.lanes[x].departures) for x in "AB"], [.5, .5])
        self.assertEqual(result.lanes["C"].vehicles[-1], 10)


class Conservation(unittest.TestCase):
    def corridor(self):
        return network(lane("W", "J1", [(0, 1.0, "L")], 150), lane("N", "J1", [(1, .4, "L"), (2, .35, None), (3, .25, None)], 80),
                       lane("L", "J2", [(0, .7, None), (1, .3, None)], 120), lane("S", "J2", [(2, 1.0, None)], 60),
                       lane("R", "J2", [(3, 1.0, "B")], 90), lane("B", "J1", [(4, 1.0, None)], 70))

    def test_no_car_appears_or_disappears(self):
        net, rng = self.corridor(), random.Random(21)
        blocked = full = 0
        for case in range(150):
            seconds = rng.randint(1, 150)
            start = {}
            for name, item in net.lanes.items():
                vehicles = rng.uniform(0, item.length_m / 10)
                recent = tuple(rng.uniform(0, .5) for _ in range(rng.choice((0, 5, 30))))
                start[name] = LaneStart(vehicles, rng.uniform(0, vehicles), recent, rng.choice((0, 0, 7)), rng.uniform(0, 3),
                                        rng.choice((None, rng.uniform(.05, .6))))
            plan = {j: [("".join(rng.choice("GgrrYy") for _ in range(size)), rng.randint(0, 40)) for _ in range(200)]
                    for j, size in (("J1", 5), ("J2", 4))}
            given = {name for name in net.lanes if not net.feeders(name) or rng.random() < .3}
            arrivals = {name: [rng.choice((0, rng.uniform(0, 1.2))) for _ in range(seconds)] for name in given}
            result = run(net, start, plan, arrivals, seconds)
            with self.subTest(case):
                for name, item in net.lanes.items():
                    values, came, left = result.lanes[name], 0.0, 0.0
                    self.assertEqual({len(v) for v in (values.vehicles, values.waiting, values.outside, values.departures, values.arrivals)},
                                     {seconds + 1})
                    room = max(start[name].vehicles, net.storage(name, P))
                    for t in range(seconds + 1):
                        came, left = came + values.arrivals[t], left + values.departures[t]
                        self.assertAlmostEqual(values.vehicles[t] + values.outside[t], start[name].vehicles + came - left, places=7)
                        self.assertTrue(-1e-9 <= values.waiting[t] <= values.vehicles[t] + 1e-7 <= room + 1e-6, (name, t))
                        self.assertTrue(values.departures[t] >= 0 and values.outside[t] >= 0)
                        full += values.outside[t] > 1
                    blocked += values.blocked_s
                # The whole network, when the model itself moves the cars from road to road.
                if given == {name for name in net.lanes if not net.feeders(name)}:
                    entered = sum(map(sum, arrivals.values()))
                    out = sum(d * m.share for name, item in net.lanes.items() for d in result.lanes[name].departures
                              for m in item.movements if m.exit_lane is None)
                    inside = sum(v.vehicles[-1] + v.outside[-1] for v in result.lanes.values()) + result.in_transit[-1]
                    self.assertAlmostEqual(inside + out, sum(s.vehicles for s in start.values()) + entered, places=6)
        self.assertGreater(blocked, 100)        # the cases do include full roads
        self.assertGreater(full, 100)

    def test_same_input_same_output(self):
        net = self.corridor()
        arrivals = {name: [.2] * 60 for name in net.lanes if not net.feeders(name)}
        plan = {"J1": [("GggrG", 30), ("rrrGr", 30)], "J2": [("GgrG", 60)]}
        start = {name: waiting(4) for name in net.lanes}
        self.assertEqual(run(net, start, plan, arrivals, 60), run(net, start, plan, arrivals, 60))


class Input(unittest.TestCase):
    def test_wrong_input_is_refused(self):
        net = network(lane("A", "J1", [(0, 1.0, "B")]), lane("B", "J2", [(0, 1.0, None)]))
        good = dict(start={"A": waiting(1), "B": waiting(1)}, plan={"J1": [("G", 5)], "J2": [("r", 5)]},
                    arrivals={"A": [0] * 5}, seconds=5)
        run(net, **good)
        for change in (dict(start={"A": waiting(1)}), dict(plan={"J1": [("G", 5)]}), dict(seconds=0), dict(seconds=6),
                       dict(arrivals={"B": [0] * 5}), dict(arrivals={"A": [0] * 4}), dict(arrivals={"A": [-1] * 5}),
                       dict(arrivals={"A": [0] * 5, "C": [0] * 5}), dict(plan={"J1": [("G", 2.5), ("r", 5)], "J2": [("r", 5)]})):
            with self.subTest(change), self.assertRaises(ValueError):
                run(net, **(good | change))
        for bad in (lambda: LaneStart(1, 2), lambda: lane("A", "J1", [(0, .5, None)]), lambda: lane("A", "J1", []),
                    lambda: network(lane("A", "J1", [(0, 1.0, "X")])), lambda: Parameters(priority_rate=0),
                    lambda: Parameters(crossing_s=1.5)):
            with self.assertRaises(ValueError):
                bad()

    def test_a_forecast_as_arrivals_per_second(self):
        self.assertEqual(per_second([3, 3, 9], [15, 30, 45]), [.2] * 15 + [0] * 15 + [.4] * 15)
        for cumulative, horizons in (([3, 2], [15, 30]), ([1, 2], [15, 15]), ([1], [15, 30])):
            with self.assertRaises(ValueError):
                per_second(cumulative, horizons)

    def test_facts_of_a_run(self):
        metadata = {"lanes": {"A_0": {"intersection_id": "J1", "length_m": 100.0}, "B_0": {"intersection_id": "J2", "length_m": 80.0}},
                    "signals": {"J1": {"movements": [{"lane_id": "A_0", "exit_lane_id": "B_0", "share": 1.0},
                                                     {"lane_id": "A_0", "exit_lane_id": "X_0", "share": 0.0}]},
                                "J2": {"movements": [{"lane_id": "B_0", "exit_lane_id": "Y_0", "share": 0.0},
                                                     {"lane_id": "B_0", "exit_lane_id": "Z_0", "share": 0.0}]}}}
        net = Network.from_metadata(metadata)
        self.assertEqual(net.lanes["A_0"], Lane("A_0", "J1", 100, 80, (Movement(0, 1.0, "B_0"), Movement(1, 0.0, None))))
        self.assertEqual([m.share for m in net.lanes["B_0"].movements], [.5, .5])     # a lane no route uses
        self.assertEqual((net.feeders("B_0"), net.feeders("A_0"), net.intersections), (["A_0"], [], ["J1", "J2"]))


if __name__ == "__main__":
    unittest.main()
