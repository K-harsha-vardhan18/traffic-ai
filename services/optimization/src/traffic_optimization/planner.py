"""Chooses green times: tries many signal plans in the queueing model and takes the best (decision 0021).

:class:`PlanModel` is the queueing model of queueing.py for many plans at once, with numpy. Both give the
same delays; a test demands it, and queueing.py stays the reference.

:class:`Planner` uses it: where are the cars now, who arrives, and which green times lead to the least
waiting in the next ``horizon_s`` seconds? It knows nothing about SUMO.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
import math
from typing import Iterable, Mapping, Sequence

import numpy as np

from traffic_simulation.baselines import Junction

from .queueing import EPSILON, LaneStart, Network, Parameters, load_parameters

# junction -> (its signal states, which of them is shown: one row per second, one column per plan or just one)
Programs = Mapping[str, tuple[Sequence[str], np.ndarray]]
Choice = tuple[int, tuple[int, ...]]             # seconds until the current green ends, and the greens after it


# ---------------------------------------------------------------- many plans at once

class PlanModel:
    """Arrays have one row per lane, in the order of ``network.lanes``, and one column per plan."""

    def __init__(self, network: Network, parameters: Parameters | None = None):
        self.network, self.p = network, parameters or load_parameters()
        self.lanes = list(network.lanes)
        index = {lane: i for i, lane in enumerate(self.lanes)}
        items = [network.lanes[lane] for lane in self.lanes]
        self.linked = np.array([bool(network.feeders(lane)) for lane in self.lanes])      # between two junctions
        self._storage = np.array([[network.storage(lane, self.p)] for lane in self.lanes])
        self._distance = np.array([[lane.distance_m] for lane in items])
        # flows[a, b]: the share of lane b's cars that go to lane a.
        self.flows = np.zeros((len(items), len(items)))
        exits = []
        for i, lane in enumerate(items):
            own = [(index[m.exit_lane], m.share) for m in lane.movements if m.share > 0 and m.exit_lane is not None]
            for target, share in own:
                self.flows[target, i] += share
            exits.append([target for target, _ in own])
        widest = max(1, max(map(len, exits)))
        self._exits = np.array([own + [len(items)] * (widest - len(own)) for own in exits])     # the extra row always has room
        self._seen: dict[tuple[int, str], tuple[bool, bool, float, bool]] = {}

    def _signal(self, lane: int, state: str) -> tuple[bool, bool, float, bool]:
        """(green, yellow, share of cars held up, some of them must even stop)."""
        key = (lane, state)
        if key not in self._seen:
            movements = [m for m in self.network.lanes[self.lanes[lane]].movements if m.share > 0]
            signals = [state[m.signal] for m in movements]
            green = any(s in "Gg" for s in signals)
            giving_way = sum(m.share for m, s in zip(movements, signals) if s == "g")
            stopped = sum(m.share for m, s in zip(movements, signals) if s not in "Gg")
            self._seen[key] = (green, not green and any(s in "yY" for s in signals), giving_way + stopped, stopped > EPSILON)
        return self._seen[key]

    def _signals(self, programs: Programs) -> list[np.ndarray]:
        """The four values of ``_signal``, each as second x lane x plan."""
        seconds = len(next(iter(programs.values()))[1])
        plans = max(shown.shape[1] for _, shown in programs.values())
        result = [np.zeros((seconds, len(self.lanes), plans), dtype=kind) for kind in (bool, bool, float, bool)]
        for i, lane in enumerate(self.lanes):
            states, shown = programs[self.network.lanes[lane].intersection_id]
            for array, values in zip(result, zip(*(self._signal(i, state) for state in states))):
                array[:, i] = np.array(values)[shown]
        return result

    def delay(self, start: Mapping[str, LaneStart], programs: Programs, arrivals: np.ndarray,
              entering: np.ndarray | None = None, weights: np.ndarray | None = None) -> np.ndarray:
        """Car-seconds spent waiting under each plan.

        ``arrivals``: cars per second, second x lane. A lane between junctions whose column is NaN gets the
        cars that the model itself sends there, as a lane left out in ``QueueModel.predict``; the controller
        gives the forecast for every lane (decision 0022). ``entering``: cars per second that are already on
        their way to each of those lanes. ``weights``: how much waiting on each lane counts."""
        p = self.p
        green, yellow, held_up, stopped = self._signals(programs)
        seconds, lanes, plans = green.shape
        if len(arrivals) < seconds:
            raise ValueError(f"arrivals must cover {seconds} s")
        missing = np.isnan(arrivals[:seconds])
        linked = missing.any(axis=0)
        if (missing != linked).any() or (linked & ~self.linked).any():
            raise ValueError("arrivals may be left out (NaN) only for whole lanes between junctions")
        starts = [start[lane] for lane in self.lanes]
        column = lambda values: np.repeat(np.array(values, dtype=float)[:, None], plans, axis=1)

        # entered[lane, k]: cars that had entered by second k - offset, as in queueing._LaneRun.
        offset = max(len(s.recent_arrivals) for s in starts)
        entered = np.zeros((lanes, offset + seconds + 1, plans))
        for i, s in enumerate(starts):
            history = [s.vehicles]
            for count in s.recent_arrivals:
                history.append(max(0.0, history[-1] - count))
            history += [history[-1]] * (offset + 1 - len(history))
            entered[i, :offset + 1] = np.array(history[::-1])[:, None]
        flat = entered.reshape(-1)
        first = np.arange(lanes)[:, None] * entered.shape[1] * plans + np.arange(plans)

        def join(second: int, queue: np.ndarray, joined: np.ndarray) -> np.ndarray:
            travel = np.maximum(0.0, self._distance - queue * p.jam_spacing_m) / p.drive_speed_mps
            at = np.maximum(0.0, second - travel + offset)
            k = at.astype(int)
            arrived, following = flat.take(first + k * plans), flat.take(first + np.minimum(k + 1, second + offset) * plans)
            return np.maximum(joined, np.minimum(arrived + (at - k) * (following - arrived), entered[:, second + offset]))

        vehicles, queue = column([s.vehicles for s in starts]), column([s.queue for s in starts])
        green_s, left_since_green = column([round(s.green_s) for s in starts]), column([s.left_since_green for s in starts])
        priority = np.array([[s.rate or p.priority_rate] for s in starts])
        yielding = np.array([[s.rate or p.yielding_rate] for s in starts])
        before_first = np.where(held_up > EPSILON, p.head_start * (1 - held_up) / np.maximum(held_up, EPSILON), 0.0)
        left, outside, waited = np.zeros((lanes, plans)), np.zeros((lanes, plans)), np.zeros((lanes, plans))
        joined = join(0, queue, queue)
        hop = max(1, p.crossing_s)
        crossing = np.zeros((seconds + hop + 1, lanes, plans))
        if entering is not None:
            crossing[1:hop + 1] = (entering * linked)[None, :, None]
        underway = crossing[1:hop + 1].sum(axis=0)
        from_outside = np.where(linked, 0.0, arrivals[:seconds])[:, :, None]
        sent = linked[:, None].astype(float)
        always_room = np.ones((1, plans))
        for t in range(1, seconds + 1):
            underway = underway - crossing[t]
            wanted = outside + from_outside[t - 1] + crossing[t]
            entering_now = np.minimum(wanted, np.maximum(0.0, self._storage - vehicles))
            outside = wanted - entering_now
            vehicles = vehicles + entering_now
            entered[:, offset + t] = entered[:, offset + t - 1] + entering_now
            joined = join(t, np.maximum(0.0, joined - left), joined)
            waiting = np.maximum(0.0, joined - left)
            # How many could leave if all roads behind the junction had room.
            is_green, held = green[t - 1], held_up[t - 1] > EPSILON
            green_s = np.where(is_green, green_s + 1, 0.0)
            left_since_green = np.where(is_green, left_since_green, 0.0)
            slow = np.where(stopped[t - 1], 0.0, yielding)
            free = np.minimum(p.priority_rate, np.maximum(0.0, before_first[t - 1] - left_since_green))
            rate = np.where(held, np.maximum(slow, free), priority)
            rate = np.where(is_green, np.where(green_s <= p.start_delay_s, 0.0, rate), yellow[t - 1] * p.yellow_rate)
            leaving = np.minimum(waiting, rate)
            demand = self.flows @ leaving
            room = np.maximum(0.0, self._storage - vehicles - outside - underway)
            fits = np.where(demand <= room, 1.0, room / np.maximum(demand, EPSILON))
            leaving = leaving * np.concatenate([fits, always_room])[self._exits].min(axis=1)
            left, left_since_green, vehicles = left + leaving, left_since_green + leaving, vehicles - leaving
            crossing[t + hop] = (self.flows @ leaving) * sent
            underway = underway + crossing[t + hop]
            waited += np.maximum(0.0, joined - left) + outside
        return waited.sum(axis=0) if weights is None else (weights[:, None] * waited).sum(axis=0)


# ---------------------------------------------------------------- choosing green times

@dataclass(frozen=True)
class Limits:
    min_green_s: float
    max_green_s: float
    longest_red_s: float                # for a lane with a waiting car


@dataclass(frozen=True)
class Signal:
    """The signal of one junction now."""
    phase: int
    spent_s: float                      # in this phase
    remaining_s: float                  # until the next phase, if nobody changes it


@dataclass(frozen=True)
class Situation:
    """What is known now, for every lane."""
    start: Mapping[str, LaneStart]
    arrivals: Sequence[np.ndarray]      # one or more forecasts, each as in ``PlanModel.delay``; all count alike
    entering: np.ndarray
    weights: np.ndarray
    red_s: Mapping[str, float]          # how long a lane with a waiting car has been red


NEXT_GREENS_S = (5, 10, 15, 20, 30, 45, 60)     # tried for the greens after the current one
LATER_GREENS_S = (20, 50)                       # for the one after that; it hardly matters
USUAL_GREEN_S = 30                              # for a junction that has no plan yet
DECISION_S = 5                                  # between two decisions; also how late a waiting car may be noticed


class Planner:
    def __init__(self, model: PlanModel, junctions: Mapping[str, Junction], limits: Limits, horizon_s: int):
        self.model, self.junctions, self.limits, self.horizon_s = model, dict(sorted(junctions.items())), limits, horizon_s
        self._lanes = {junction: [lane for lane in model.lanes if model.network.lanes[lane].intersection_id == junction]
                       for junction in self.junctions}
        # junction -> (when it was made, phase in every second after that)
        self._plans: dict[str, tuple[float, list[int]]] = {}

    # ------------------------------------------------------------ plans

    def phases(self, junction: Junction, phase: int, remaining_s: int, greens_s: Sequence[int], seconds: int) -> list[int]:
        """The phase in every second: the current one ends after ``remaining_s``, then the others follow in
        their fixed order. The last of ``greens_s`` is used for all later greens."""
        result, greens = [phase] * remaining_s, list(greens_s)
        while len(result) < seconds:
            phase = (phase + 1) % len(junction.states)
            if phase in junction.greens:
                result += [phase] * (greens.pop(0) if len(greens) > 1 else greens[0])
            else:
                result += [phase] * round(junction.durations[phase])
        return result[:seconds]

    def _expected(self, name: str, now_s: float, signal: Signal) -> list[int]:
        """What a junction will do if its last plan is kept."""
        junction, usual = self.junctions[name], min(USUAL_GREEN_S, math.floor(self.limits.max_green_s))
        made_s, plan = self._plans.get(name, (now_s, []))
        elapsed = round(now_s - made_s)
        if 0 < elapsed < len(plan) and plan[elapsed - 1] == signal.phase:
            plan = plan[elapsed:]
            return plan + self.phases(junction, plan[-1], 0, [usual], self.horizon_s)[:self.horizon_s - len(plan)]
        return self.phases(junction, signal.phase, max(0, round(signal.remaining_s)), [usual], self.horizon_s)

    def overshoot(self, name: str, phase: int, remaining_s: int, greens_s: Sequence[int], red_s: Mapping[str, float]) -> float:
        """By how many seconds the red of the worst lane with a waiting car would exceed the limit."""
        junction, next_green, at, greens = self.junctions[name], {}, remaining_s, list(greens_s)
        for step in range(1, len(junction.states) + 1):
            upcoming = (phase + step) % len(junction.states)
            if upcoming in junction.greens:
                next_green[upcoming] = at
                at += greens.pop(0) if len(greens) > 1 else greens[0]
            else:
                at += round(junction.durations[upcoming])
        worst = 0.0
        for lane in self._lanes[name]:
            if red_s.get(lane, 0) > 0:
                own = [second for green, second in next_green.items() if lane in junction.served[green]]
                if own:
                    # A waiting car is noticed up to one decision late.
                    worst = max(worst, red_s[lane] + min(own) - (self.limits.longest_red_s - DECISION_S))
        return worst

    # ------------------------------------------------------------ decisions

    def decide(self, now_s: float, signals: Mapping[str, Signal], situation: Situation) -> dict[str, float]:
        """For each junction that is green: how many more seconds its green should last."""
        expected = {name: self._expected(name, now_s, signals[name]) for name in self.junctions}
        chosen = {}
        for name, junction in self.junctions.items():
            signal = signals[name]
            if signal.phase not in junction.greens:
                continue
            soonest = max(0, math.ceil(self.limits.min_green_s - signal.spent_s - EPSILON))
            latest = math.floor(self.limits.max_green_s - signal.spent_s + EPSILON)
            if latest < soonest:            # no whole second lies between the limits
                chosen[name] = max(0.0, self.limits.min_green_s - signal.spent_s)
                continue
            remaining, expected[name] = self._best(name, signal.phase, soonest, latest, expected, situation)
            # Keep it at least until after the next decision, which can then still end it at once.
            chosen[name] = float(remaining if remaining < DECISION_S else min(max(DECISION_S + 1, remaining), latest))
        self._plans = {name: (now_s, plan) for name, plan in expected.items()}
        return chosen

    def _best(self, name: str, phase: int, soonest: int, latest: int, expected: Mapping[str, list[int]],
              situation: Situation) -> tuple[int, list[int]]:
        """(remaining green, phase in every second) of the best plan for one junction."""
        junction = self.junctions[name]
        remaining = sorted({s for s in (soonest, *range(DECISION_S), *range(DECISION_S, latest, DECISION_S), latest) if soonest <= s <= latest})
        shortest, longest = math.ceil(self.limits.min_green_s), math.floor(self.limits.max_green_s)
        following, later = ([*dict.fromkeys(max(shortest, min(longest, s)) for s in values)] for values in (NEXT_GREENS_S, LATER_GREENS_S))
        compare = lambda plans: self._compare(name, phase, plans, expected, situation)
        others = len(junction.greens) - 1
        if others <= 1:
            (best, _), phases = compare([(r, (a, b)) for r, a, b in product(remaining, following, later)])
            return best, phases
        # More phases: trying all combinations would take too long. First the current and the next green,
        # then every later green by itself, then the current one again.
        rest = [following[len(following) // 2]] * (others - 1) + [later[0]]
        (best, greens), _ = compare([(r, (a, *rest)) for r, a in product(remaining, following)])
        for k in range(1, others):
            (best, greens), _ = compare([(best, (*greens[:k], a, *greens[k + 1:])) for a in following])
        (best, _), phases = compare([(r, greens) for r in remaining])
        return best, phases

    def _compare(self, name: str, phase: int, plans: Iterable[Choice], expected: Mapping[str, list[int]],
                 situation: Situation) -> tuple[Choice, list[int]]:
        """The best of these plans, and its phase in every second."""
        # Plans that differ only after the horizon are the same plan; of those, the least red counts.
        distinct: dict[tuple[int, ...], tuple[float, Choice]] = {}
        for remaining_s, greens_s in plans:
            key = tuple(self.phases(self.junctions[name], phase, remaining_s, greens_s, self.horizon_s))
            beyond = self.overshoot(name, phase, remaining_s, greens_s, situation.red_s)
            if key not in distinct or beyond < distinct[key][0]:
                distinct[key] = beyond, (remaining_s, tuple(greens_s))
        # First as little red beyond the limit as possible, then the least waiting.
        least = min(beyond for beyond, _ in distinct.values())
        keys = [key for key, (beyond, _) in distinct.items() if beyond <= least + EPSILON]
        programs = {other: (self.junctions[other].states, np.array(plan)[:, None]) for other, plan in expected.items()}
        programs[name] = (self.junctions[name].states, np.array(keys).T)
        cost = sum(self.model.delay(situation.start, programs, arrivals, situation.entering, situation.weights)
                   for arrivals in situation.arrivals)
        best = keys[int(np.argmin(cost))]
        return distinct[best][1], list(best)
