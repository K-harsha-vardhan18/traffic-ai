"""Choosing green times (decision 0021, plan step 23). No SUMO here; see test_controller.py for that."""
import random
import unittest

import numpy as np

from traffic_optimization.planner import DECISION_S, Limits, Planner, PlanModel, Signal, Situation
from traffic_optimization.queueing import Lane, LaneStart, Movement, Network, Parameters, QueueModel
from traffic_simulation.baselines import Junction

P = Parameters(drive_speed_mps=10, start_delay_s=2, priority_rate=0.5, yielding_rate=0.125, yellow_rate=0.25,
               jam_spacing_m=10, blocking_spacing_m=10, crossing_s=3, head_start=0.5)
CLEARANCE = (("y", 3), ("r", 2))


def lane(name, junction, movements, length=200.0):
    return Lane(name, junction, length, length, tuple(Movement(*m) for m in movements))


def crossing(roads, green_s=30.0):
    """A junction where every road has a green phase of its own, in this order."""
    phases = [{"state": "".join(("G" if light == "G" else light) if i == k else "r" for i in range(len(roads))), "duration_s": seconds}
              for k in range(len(roads)) for light, seconds in (("G", green_s), *CLEARANCE)]
    return {"phases": phases, "movements": [{"lane_id": road, "exit_lane_id": "out", "movement": "straight", "share": 1.0} for road in roads]}


def planner(roads="AB", limits=Limits(5, 60, 120), horizon_s=60, length=200.0):
    network = Network({road: lane(road, "J1", [(k, 1.0, None)], length) for k, road in enumerate(roads)})
    return Planner(PlanModel(network, P), {"J1": Junction(crossing(roads))}, limits, horizon_s)


def situation(item, queues, arrivals=None, weights=None, red_s=None, **other):
    """Queues in cars, arrivals in cars per second, by lane."""
    lanes = item.model.lanes
    start = {name: LaneStart(queues.get(name, 0), queues.get(name, 0), **other.get(name, {})) for name in lanes}
    rates = np.tile([(arrivals or {}).get(name, 0.0) for name in lanes], (item.horizon_s, 1))
    return Situation(start, [rates], np.zeros(len(lanes)), np.array([(weights or {}).get(name, 1.0) for name in lanes]), red_s or {})


def decide(item, spent=20.0, phase=0, now=100.0, **known):
    return item.decide(now, {"J1": Signal(phase, spent, 10)}, situation(item, **known)).get("J1")


class SameAsTheReference(unittest.TestCase):
    """Two junctions in a row, short roads that fill up, shared lanes, cars that give way."""
    NETWORK = Network({item.id: item for item in (
        lane("W", "J1", [(0, .7, "M"), (1, .3, None)]), lane("N", "J1", [(2, .4, "M"), (3, .6, None)]),
        lane("M", "J2", [(0, .5, None), (1, .5, None)], 60.0), lane("S", "J2", [(2, 1.0, None)], 100.0))})
    STATES = {"J1": ["GGrr", "yyrr", "rrrr", "rrGg", "rryy", "Grrr"], "J2": ["Ggr", "yyr", "rrr", "rrG", "grr"]}

    def test_random_plans(self):
        """Arrivals on the road between the junctions from the model itself, or given (decision 0022)."""
        rnd, seconds, plans = random.Random(7), 70, 6
        spaced = Parameters(**{**P.__dict__, "blocking_spacing_m": 13.0})
        model, reference = PlanModel(self.NETWORK, spaced), QueueModel(self.NETWORK, spaced)
        blocked = False
        for case in range(60):
            start = {}
            for name, item in self.NETWORK.lanes.items():
                cars = rnd.uniform(0, item.length_m / 10)
                start[name] = LaneStart(cars, rnd.uniform(0, cars), tuple(rnd.choice((0, .2, .5)) for _ in range(rnd.choice((0, 5, 30)))),
                                        rnd.choice((0, 0, 1, 9)), rnd.choice((0, 1, 3)), rnd.choice((None, .3)))
            arrivals = np.array([[rnd.choice((0, .1, .6)) for _ in model.lanes] for _ in range(seconds)])
            programs = {name: (states, np.array([[rnd.randrange(len(states)) for _ in range(plans)] for _ in range(seconds // 7)]).repeat(7, axis=0))
                        for name, states in self.STATES.items()}
            given = case % 2 == 1
            own = {name: arrivals[:, i].tolist() for i, name in enumerate(model.lanes) if given or name != "M"}
            if not given:
                arrivals[:, model.lanes.index("M")] = np.nan
            result = model.delay(start, programs, arrivals, entering=np.full(4, .2) if case % 4 == 1 else None)
            for k in range(plans):
                plan = {name: [(states[s], 1) for s in shown[:, k]] for name, (states, shown) in programs.items()}
                expected = reference.predict(start, plan, own, seconds)
                self.assertAlmostEqual(result[k], expected.delay_s, places=8)
                blocked |= any(values.blocked_s > 0 for values in expected.lanes.values())
        self.assertTrue(blocked)                # the cases include full roads

    def test_arrivals_left_out_only_for_roads_between_junctions(self):
        model = PlanModel(self.NETWORK, P)
        programs = {name: (states, np.zeros((10, 1), dtype=int)) for name, states in self.STATES.items()}
        start = {name: LaneStart() for name in model.lanes}
        for column, rows in ((model.lanes.index("W"), slice(None)), (model.lanes.index("M"), slice(0, 3))):
            arrivals = np.zeros((10, 4))
            arrivals[rows, column] = np.nan
            with self.assertRaises(ValueError):
                model.delay(start, programs, arrivals)

    def test_a_road_between_junctions_is_full_sooner(self):
        """M is 60 m: 6 standing cars, but full with 4 when a car needs 15 m there; roads from outside keep 10 m."""
        spaced = Parameters(**{**P.__dict__, "blocking_spacing_m": 15.0})
        model = PlanModel(self.NETWORK, spaced)
        self.assertEqual(dict(zip(model.lanes, model._storage[:, 0].tolist())), {"W": 20.0, "N": 20.0, "M": 4.0, "S": 10.0})
        self.assertEqual(self.NETWORK.storage("M", spaced), 4.0)

    def test_weights_and_cars_on_their_way(self):
        model = PlanModel(self.NETWORK, P)
        programs = {name: (["r" * len(states[0])], np.zeros((10, 1), dtype=int)) for name, states in self.STATES.items()}
        start, none = {name: LaneStart(2, 2) for name in model.lanes}, np.zeros((10, 4))
        none[:, model.lanes.index("M")] = np.nan       # M gets what the model sends
        self.assertEqual(model.delay(start, programs, none)[0], 4 * 2 * 10)
        self.assertEqual(model.delay(start, programs, none, weights=np.array([1, 0, 0, 3]))[0], (1 + 3) * 2 * 10)
        more = model.delay({**start, "M": LaneStart(5, 5)}, programs, none, entering=np.full(4, .5))[0]
        # Half a car arrives in each of 3 s, and only on M, not on roads from outside. M has room for 6: the
        # third half waits outside. The first one needs 1 s to the queue, so 0, 0.5 and then 1.5 more wait.
        self.assertEqual(more, (2 * 3 + 5) * 10 + 0 + .5 + 1.5 * 8)


class Neighbourhoods(unittest.TestCase):
    """Decision 0024: every junction is scored on its own lanes and those next to them, all in one calculation."""
    NETWORK = SameAsTheReference.NETWORK
    STATES = SameAsTheReference.STATES

    def case(self, rnd, model, seconds=40, plans=5):
        start = {}
        for name, item in self.NETWORK.lanes.items():
            cars = rnd.uniform(0, item.length_m / 10)
            start[name] = LaneStart(cars, rnd.uniform(0, cars), tuple(rnd.choice((0, .2, .5)) for _ in range(rnd.choice((0, 5)))))
        arrivals = np.array([[rnd.choice((0, .1, .6)) for _ in model.lanes] for _ in range(seconds)])
        programs = {name: (states, np.array([[rnd.randrange(len(states)) for _ in range(plans)] for _ in range(seconds // 5)]).repeat(5, axis=0))
                    for name, states in self.STATES.items()}
        return start, programs, arrivals

    def test_one_block_of_every_lane_is_the_whole_model(self):
        rnd, model = random.Random(5), PlanModel(self.NETWORK, P)
        both = model.part_of([("a", model.lanes), ("b", list(reversed(model.lanes)))])
        for _ in range(20):
            start, programs, arrivals = self.case(rnd, model)
            weights = np.array([rnd.choice((1.0, 2.5)) for _ in model.lanes])
            whole = model.delay(start, programs, arrivals, np.full(4, .1), weights)
            by_block = both.delay_by_block(start, {"a": programs, "b": programs}, arrivals, np.full(4, .1), weights)
            np.testing.assert_allclose(by_block, [whole, whole], rtol=1e-12)

    def test_cars_that_leave_a_block_always_find_room(self):
        """W sends 70% of its cars to M, which is full and red: alone in its block, W does not see that."""
        model = PlanModel(self.NETWORK, P)
        alone = PlanModel(Network({"W": lane("W", "J1", [(0, .7, None), (1, .3, None)])}), P)
        start = {name: LaneStart(10, 10) for name in model.lanes} | {"M": LaneStart(6, 6)}
        programs = {"J1": (["GGrr"], np.zeros((30, 1), dtype=int)), "J2": (["rrr"], np.zeros((30, 1), dtype=int))}
        arrivals, only_w = np.zeros((30, 4)), np.array([float(name == "W") for name in model.lanes])
        part = model.part_of([("W", ["W"]), ("W and M", ["W", "M"])])
        by_block = part.delay_by_block(start, {"W": programs, "W and M": programs}, arrivals, weights=only_w)[:, 0]
        self.assertEqual(by_block[0], alone.delay({"W": start["W"]}, {"J1": programs["J1"]}, np.zeros((30, 1)))[0])
        self.assertGreater(by_block[1], by_block[0] + 50)

    def test_the_neighbourhood_of_a_junction(self):
        """J1's own lanes, and M, which they feed; J2's own lanes, and W and N, which feed M."""
        item = Planner(PlanModel(self.NETWORK, P), {"J1": Junction(crossing("WN")), "J2": Junction(crossing("MS"))}, Limits(5, 60, 120), 60)
        self.assertEqual(item._near, {"J1": ["W", "N", "M"], "J2": ["W", "N", "M", "S"]})

    def test_each_junction_assumes_its_neighbours_keep_their_last_plan(self):
        """Both junctions decide at once, from the plans made 5 s before: the same as deciding one at a time
        when the other's choice does not change its plan."""
        network = Network({item.id: item for item in (
            lane("A", "J1", [(0, 1.0, None)]), lane("B", "J1", [(1, 1.0, None)]),
            lane("C", "J2", [(0, 1.0, None)]), lane("D", "J2", [(1, 1.0, None)]))})
        junctions = {"J1": Junction(crossing("AB")), "J2": Junction(crossing("CD"))}
        together = Planner(PlanModel(network, P), junctions, Limits(5, 60, 120), 60)
        signals = {"J1": Signal(0, 20, 10), "J2": Signal(0, 20, 10)}
        chosen = together.decide(100, signals, situation(together, {"A": 1, "B": 8, "C": 8, "D": 0}, arrivals={"C": .4}))
        for name in junctions:
            alone = planner("AB")
            own = {"J1": {"A": 1, "B": 8}, "J2": {"A": 8, "B": 0}}[name]
            self.assertEqual(chosen[name], decide(alone, queues=own, arrivals={"A": .4} if name == "J2" else None))


class Choices(unittest.TestCase):
    def test_nobody_waits_elsewhere(self):
        self.assertGreater(decide(planner(), queues={"A": 5}, arrivals={"A": .3}), DECISION_S)

    def test_somebody_waits_and_nobody_comes_here(self):
        self.assertEqual(decide(planner(), queues={"B": 5}), 0)

    def test_the_green_ends_when_its_queue_is_gone(self):
        # Two cars take 4 s; the plan may end a green between two decisions.
        remaining = decide(planner(), queues={"A": 1.5, "B": 8}, A={"green_s": 20.0})
        self.assertTrue(1 <= remaining <= 4, remaining)

    def test_long_waits_count_extra(self):
        known = dict(queues={"A": 9, "B": 6}, arrivals={"A": .45}, A={"green_s": 20.0})
        self.assertGreater(decide(planner(), **known), DECISION_S)
        self.assertLess(decide(planner(), **known, weights={"B": 6.0}), DECISION_S)

    def test_a_full_road_ahead_is_not_fed(self):
        """The same queues at J1; the road behind it is empty and green, or full and red."""
        network = Network({item.id: item for item in (
            lane("W", "J1", [(0, 1.0, "M")]), lane("N", "J1", [(1, 1.0, None)]),
            lane("M", "J2", [(0, 1.0, None)], 60.0), lane("S", "J2", [(1, 1.0, None)]))})
        item = Planner(PlanModel(network, P), {"J1": Junction(crossing("WN")), "J2": Junction(crossing("MS"))}, Limits(5, 60, 120), 60)
        signals = {"J1": Signal(0, 20, 10), "J2": Signal(0, 1, 29)}
        room = item.decide(100, signals, situation(item, {"W": 10, "N": 3, "S": 10}, W={"green_s": 20.0}))["J1"]
        signals["J2"] = Signal(3, 1, 29)
        full = item.decide(200, signals, situation(item, {"W": 10, "N": 3, "S": 10, "M": 6}, W={"green_s": 20.0}))["J1"]
        self.assertEqual(full, 0)
        self.assertGreater(room, DECISION_S)

    def test_several_forecasts_count_alike(self):
        item = planner()
        known = situation(item, {"A": 4, "B": 4})
        busy = np.tile([.8, 0.0], (60, 1))
        calm = np.zeros((60, 2))
        both = Situation(known.start, [busy, calm], known.entering, known.weights, {})
        costs = [item.model.delay(known.start, {"J1": (item.junctions["J1"].states, np.zeros((60, 1), dtype=int))}, a)[0] for a in (busy, calm)]
        self.assertGreater(costs[0], costs[1])
        self.assertIn("J1", item.decide(0, {"J1": Signal(0, 20, 10)}, both))


class LimitsAreKept(unittest.TestCase):
    def test_shortest_and_longest_green(self):
        item = planner(limits=Limits(10, 40, 120))
        self.assertEqual(decide(item, spent=4, queues={"B": 9}), 6)                             # not before 10 s
        self.assertEqual(decide(item, spent=40, queues={"A": 9}, arrivals={"A": .5}), 0)        # not after 40 s
        self.assertEqual(decide(item, spent=38, queues={"A": 9}, arrivals={"A": .5}, A={"green_s": 38.0}), 2)
        self.assertEqual(decide(planner(limits=Limits(7.5, 7.5, 120)), spent=5, queues={"A": 9}), 2.5)

    def test_yellow_and_all_red_are_left_alone(self):
        for phase in (1, 2, 4, 5):
            self.assertIsNone(decide(planner(), phase=phase, queues={"A": 5, "B": 5}))

    def test_random_situations_give_valid_times(self):
        rnd = random.Random(3)
        for roads in ("AB", "ABCD"):
            for _ in range(60):
                shortest, spent = rnd.choice((5, 8, 12.5)), rnd.choice((0, 3, 5, 20.5, 59, 60))
                item = planner(roads, Limits(shortest, 60, rnd.choice((20, 120))))
                queues = {road: rnd.choice((0, 3, 20)) for road in roads}
                remaining = decide(item, spent=spent, phase=3 * rnd.randrange(len(roads)), queues=queues,
                                   arrivals={road: rnd.choice((0, .2, .6)) for road in roads},
                                   red_s={road: rnd.choice((0, 30, 130)) for road in roads})
                self.assertTrue(shortest <= spent + remaining <= 60 or remaining == 0 and spent >= shortest, (spent, remaining))

    def test_the_last_plan_is_kept_in_mind(self):
        item = planner()
        decide(item, queues={"B": 8}, now=100)                      # A's green ends now: yellow, all-red, then B
        plan = item._expected("J1", 105, Signal(2, 2, 0))
        self.assertEqual((plan[0], len(plan)), (3, 60))             # B's green begins in the next second
        self.assertEqual(plan, item._plans["J1"][1][5:] + plan[55:])
        # The signal did something else than planned: start again from what it shows.
        self.assertEqual(item._expected("J1", 105, Signal(0, 25, 4))[:5], [0] * 4 + [1])


def simulate(item, queues, arrivals, seconds, spent=0.0):
    """The planner in a loop with the queueing model as the road. Returns the longest red per road while a
    car waited, in seconds."""
    roads, junction = item.model.lanes, item.junctions["J1"]
    model, start = QueueModel(item.model.network, P), {road: LaneStart(queues.get(road, 0), queues.get(road, 0)) for road in roads}
    phase, remaining = 0, 30.0
    red, longest = dict.fromkeys(roads, 0.0), dict.fromkeys(roads, 0.0)
    for now in range(0, seconds, DECISION_S):
        known = Situation(start, [np.tile([arrivals.get(road, 0.0) for road in roads], (item.horizon_s, 1))], np.zeros(len(roads)),
                          np.ones(len(roads)), dict(red))
        remaining = item.decide(now, {"J1": Signal(phase, spent, remaining)}, known).get("J1", remaining)
        shown = []
        for _ in range(DECISION_S):
            if remaining <= 0:
                phase = (phase + 1) % len(junction.states)
                spent, remaining = 0.0, float(junction.durations[phase])
            shown.append(junction.states[phase])
            spent, remaining = spent + 1, remaining - 1
        result = model.predict(start, {"J1": [(state, 1) for state in shown]}, {road: [arrivals.get(road, 0.0)] * DECISION_S for road in roads}, DECISION_S)
        for k, road in enumerate(roads):
            for second, state in enumerate(shown, start=1):
                # A car waits once a whole one has arrived.
                red[road] = 0.0 if state[k] == "G" else red[road] + 1 if red[road] or result.lanes[road].waiting[second] >= 1 else 0.0
                longest[road] = max(longest[road], red[road])
            end = result.lanes[road]
            start[road] = LaneStart(end.vehicles[-1], min(end.waiting[-1], end.vehicles[-1]), green_s=spent if shown[-1][k] == "G" else 0.0)
    return longest


class LimitOnRed(unittest.TestCase):
    """Change 6: a road with a waiting car gets green in time, however busy the others are."""
    BUSY = {"A": 0.48, "B": 0.004}

    def test_one_busy_and_one_quiet_road(self):
        free = simulate(planner(limits=Limits(5, 600, 10_000)), {"A": 15}, self.BUSY, 1500)
        limited = simulate(planner(limits=Limits(5, 600, 120)), {"A": 15}, self.BUSY, 1500)
        self.assertGreater(free["B"], 200)
        self.assertLessEqual(limited["B"], 120)
        self.assertGreater(limited["B"], 60)            # it is a limit, not a fixed rhythm

    def test_four_phases(self):
        """Every phase may last 60 s, so without the limit a road can be red for far more than 120 s."""
        arrivals = {"A": .25, "B": .25, "C": .25, "D": .004}
        queues = {"A": 18, "B": 18, "C": 18, "D": 1}
        self.assertGreater(simulate(planner("ABCD", Limits(5, 60, 10_000)), queues, arrivals, 1200)["D"], 150)
        limited = simulate(planner("ABCD", Limits(5, 60, 120)), queues, arrivals, 1200)
        self.assertLessEqual(max(limited.values()), 120, limited)

    def test_if_it_cannot_be_kept_the_overshoot_is_smallest(self):
        item = planner("ABCD", Limits(5, 60, 30))
        # D is far beyond the limit and two greens away: end this green now, whatever it costs A.
        known = dict(queues={"A": 18, "B": 18, "C": 18, "D": 1}, arrivals={"A": .5})
        self.assertEqual(decide(item, **known, red_s={"D": 100}), 0)
        self.assertGreater(decide(planner("ABCD", Limits(5, 60, 10_000)), **known, red_s={"D": 100}), 0)
        self.assertEqual(item.overshoot("J1", 0, 0, (5, 5, 5), {"D": 100}), 100 + 5 + 10 + 10 - (30 - DECISION_S))
        self.assertEqual(item.overshoot("J1", 0, 7, (5, 5, 5), {"B": 3}), 0)
        # After B only the least possible: the next greens are as short as they may be.
        self.assertEqual(item._plans["J1"][1][5:10], [3] * 5)
        self.assertEqual(item._plans["J1"][1][10], 4)

    def test_a_road_without_a_waiting_car_has_no_limit(self):
        item = planner(limits=Limits(5, 300, 60))
        self.assertGreater(decide(item, spent=200, queues={"A": 10}, arrivals={"A": .4}, red_s={"B": 0}), DECISION_S)


if __name__ == "__main__":
    unittest.main()
