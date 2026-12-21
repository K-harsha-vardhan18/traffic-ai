"""How a jam spreads through the network (decision 0025).

From the spillback events of a run (decision 0013) and the movements of every signal (``signal_facts``):

- a spillback on a lane is **passed on** when it starts while a lane that this lane feeds (one of its own
  movements, past the junction) already has a spillback that started earlier and has not ended: the jam has
  crossed that junction;
- a **chain** is a run of such hand-offs. Every hand-off crosses a junction, so its length is the number of
  roads in a row that filled up: a spillback that nobody passed on is a chain of 1, and a run without
  spillbacks has a longest chain of 0.

It reads SUMO's exact data through the spillback events, so it is for evaluation only; no controller sees it.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping


def feeds(signal_facts: Mapping[str, Mapping[str, Any]]) -> dict[str, frozenset[str]]:
    """Incoming lane -> the lanes behind its junction that its movements lead into."""
    found: dict[str, set[str]] = {}
    for facts in signal_facts.values():
        for movement in facts["movements"]:
            found.setdefault(movement["lane_id"], set()).add(movement["exit_lane_id"])
    return {lane: frozenset(exits) for lane, exits in sorted(found.items())}


def _open_at(event: Mapping[str, Any], time_s: float) -> bool:
    """Started before ``time_s`` and not ended by then; an ongoing event never ended."""
    return event["start_s"] < time_s and (event["end_s"] is None or event["end_s"] > time_s)


def spread(events: Iterable[Mapping[str, Any]], lane_feeds: Mapping[str, frozenset[str]]) -> dict[str, int]:
    """``events``: as in spillback.json (``lane_id``, ``start_s``, ``end_s`` or None when still open)."""
    ordered = sorted(events, key=lambda e: (e["start_s"], e["lane_id"]))
    lengths: list[int] = []
    for k, event in enumerate(ordered):
        exits = lane_feeds.get(event["lane_id"], frozenset())
        before = [lengths[j] for j, other in enumerate(ordered[:k]) if other["lane_id"] in exits and _open_at(other, event["start_s"])]
        lengths.append(1 + max(before, default=0))
    return {"passed_on_spillbacks": sum(length > 1 for length in lengths), "longest_chain_roads": max(lengths, default=0)}
