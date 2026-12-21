"""Code-generated signalized grid networks and their route sets; no SUMO import needed.

One generator builds every network, so the 3-intersection corridor (1 x 3) and
10+ intersection grids (e.g. 3 x 4) differ only in parameters.

Naming (stable, so recorded runs stay comparable):
- Signalized junctions ``J1 .. J{rows*columns}``, numbered row-major from the
  north-west; row 0 is the northernmost (y = 0), rows extend south.
- Boundary nodes: ``N{c}``/``S{c}`` above/below each column ``c`` (1-based),
  ``W{r}``/``E{r}`` left/right of each row ``r`` (1-based). With a single row
  they are just ``W`` and ``E``.
- Edges are named ``{from}_{to}``; lanes are SUMO's ``{edge}_{index}``.
East-west edges get priority 2 and north-south edges priority 1.

Two options (decision 0024; without them every network and route stays as it was):
- ``turn_lanes``: every road has two lanes, lane 0 for straight and right, lane 1 only for left turns.
  Turns lead into every lane of the next road, so SUMO puts each car into the lane of its next turn
  before the sensors see it. SUMO's signal programs then get a protected left-turn green.
- ``turn_share``: at every junction this share of the cars turns, half left and half right; each car turns
  at most once, then drives straight to the edge of the network.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import xml.etree.ElementTree as ET


@dataclass(frozen=True)
class NetworkSpec:
    id: str = "corridor-3"
    rows: int = 1
    columns: int = 3
    spacing_m: float = 300              # distance between neighbouring junctions
    arm_length_m: float = 250           # north/south boundary arm length
    boundary_length_m: float = 300      # west/east boundary arm length
    lanes_per_direction: int = 1
    speed_mps: float = 13.89
    turn_lanes: bool = False
    turn_share: float | None = None     # None: the routes of decision 0003

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("network id must be a non-empty string")
        for name in ("rows", "columns", "lanes_per_direction"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"network {name} must be a positive integer")
        if self.rows * self.columns > 400:
            raise ValueError("network is limited to 400 signalized junctions")
        for name in ("spacing_m", "arm_length_m", "boundary_length_m", "speed_mps"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"network {name} must be a positive number")
        if not isinstance(self.turn_lanes, bool):
            raise ValueError("network turn_lanes must be true or false")
        if self.turn_lanes and self.lanes_per_direction != 1:
            raise ValueError("network turn_lanes needs lanes_per_direction 1 (it makes the two lanes itself)")
        share = self.turn_share
        if share is not None and (isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 < share < 1):
            raise ValueError("network turn_share must be a number between 0 and 1")

    @property
    def junction_count(self) -> int:
        return self.rows * self.columns

    @property
    def lanes_per_road(self) -> int:
        return 2 if self.turn_lanes else self.lanes_per_direction


def junction(spec: NetworkSpec, row: int, column: int) -> str:
    return f"J{row * spec.columns + column + 1}"


def junction_ids(spec: NetworkSpec) -> list[str]:
    return [junction(spec, r, c) for r in range(spec.rows) for c in range(spec.columns)]


def west(spec: NetworkSpec, row: int) -> str:
    return "W" if spec.rows == 1 else f"W{row + 1}"


def east(spec: NetworkSpec, row: int) -> str:
    return "E" if spec.rows == 1 else f"E{row + 1}"


def north(column: int) -> str:
    return f"N{column + 1}"


def south(column: int) -> str:
    return f"S{column + 1}"


def _num(value: float) -> str:
    return f"{value:g}"


def _nodes(spec: NetworkSpec):
    s, last_x, last_y = spec.spacing_m, (spec.columns - 1) * spec.spacing_m, -(spec.rows - 1) * spec.spacing_m
    for r in range(spec.rows):
        y = -r * s
        yield west(spec, r), -spec.boundary_length_m, y, "priority"
        for c in range(spec.columns):
            yield junction(spec, r, c), c * s, y, "traffic_light"
        yield east(spec, r), last_x + spec.boundary_length_m, y, "priority"
    for c in range(spec.columns):
        yield north(c), c * s, spec.arm_length_m, "priority"
        yield south(c), c * s, last_y - spec.arm_length_m, "priority"


def _edges(spec: NetworkSpec):
    """(from, to, priority) pairs, each road listed in both directions."""
    for r in range(spec.rows):
        chain = [west(spec, r)] + [junction(spec, r, c) for c in range(spec.columns)] + [east(spec, r)]
        for a, b in zip(chain, chain[1:]):
            yield a, b, 2
            yield b, a, 2
    for c in range(spec.columns):
        for r in range(spec.rows):
            j = junction(spec, r, c)
            up = north(c) if r == 0 else junction(spec, r - 1, c)
            if r == 0:
                yield j, up, 1
                yield up, j, 1
            if r == spec.rows - 1:
                yield j, south(c), 1
                yield south(c), j, 1
            else:
                below = junction(spec, r + 1, c)
                yield j, below, 1
                yield below, j, 1


def write_plain_xml(spec: NetworkSpec, directory: Path, stem: str = "network") -> tuple[Path, Path]:
    """Write SUMO plain node and edge files; returns (nod path, edg path)."""
    directory = Path(directory)
    nodes = ET.Element("nodes")
    for node_id, x, y, kind in _nodes(spec):
        ET.SubElement(nodes, "node", id=node_id, x=_num(x), y=_num(y), type=kind)
    edges = ET.Element("edges")
    for a, b, priority in _edges(spec):
        ET.SubElement(edges, "edge", {"id": f"{a}_{b}", "from": a, "to": b,
                                      "numLanes": str(spec.lanes_per_road),
                                      "speed": _num(spec.speed_mps), "priority": str(priority)})
    paths = []
    for root, suffix in ((nodes, "nod"), (edges, "edg")):
        ET.indent(root)
        path = directory / f"{stem}.{suffix}.xml"
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
        paths.append(path)
    return paths[0], paths[1]


def turn(spec: NetworkSpec, road: str, following: str) -> str:
    """``straight``, ``left`` or ``right``: the turn from ``road`` into ``following`` at their junction."""
    where = {node: (x, y) for node, x, y, _ in _nodes(spec)}
    (a, b), (_, c) = road.split("_"), following.split("_")
    (ax, ay), (bx, by), (cx, cy) = where[a], where[b], where[c]
    cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
    return "straight" if abs(cross) < 1e-9 else ("left" if cross > 0 else "right")


def write_connections(spec: NetworkSpec, directory: Path, stem: str = "network") -> Path | None:
    """With turn lanes: SUMO's plain connection file (which lane each turn starts from); else None."""
    if not spec.turn_lanes:
        return None
    signals = set(junction_ids(spec))
    roads = [f"{a}_{b}" for a, b, _ in _edges(spec)]
    root = ET.Element("connections")
    for road in roads:
        a, b = road.split("_")
        if b not in signals:
            continue
        for following in roads:
            start, end = following.split("_")
            if start != b or end == a:          # no turnarounds
                continue
            lane = "1" if turn(spec, road, following) == "left" else "0"
            for to_lane in range(spec.lanes_per_road):
                ET.SubElement(root, "connection", {"from": road, "to": following, "fromLane": lane, "toLane": str(to_lane)})
    ET.indent(root)
    path = Path(directory) / f"{stem}.con.xml"
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def weighted_routes(spec: NetworkSpec) -> list[tuple[tuple[str, ...], float]]:
    """Every route (edge ids, starting at a boundary entry) and the share of its entry's cars that take it."""
    if spec.turn_share is None:
        routes = _first_junction_routes(spec)
        per_entry: dict[str, int] = {}
        for route in routes:
            per_entry[route[0]] = per_entry.get(route[0], 0) + 1
        return [(route, 1 / per_entry[route[0]]) for route in routes]
    return _one_turn_routes(spec, spec.turn_share)


def route_choices(spec: NetworkSpec) -> list[tuple[str, ...]]:
    """Routes as edge-id tuples; each starts at a boundary entry edge (see ``weighted_routes``)."""
    return [route for route, _ in weighted_routes(spec)]


def _path(nodes) -> tuple[str, ...]:
    return tuple(f"{a}_{b}" for a, b in zip(nodes, nodes[1:]))


def _one_turn_routes(spec: NetworkSpec, share: float) -> list[tuple[tuple[str, ...], float]]:
    """At every junction ``share`` of the cars turn, half left and half right, at most once per car."""
    rows, columns, routes = spec.rows, spec.columns, []

    def streets(source, junctions, sink, side_streets):
        # side_streets(k): (left, right) node lists after turning at the k-th junction
        routes.append((_path([source, *junctions, sink]), (1 - share) ** len(junctions)))
        for k in range(len(junctions)):
            for nodes in side_streets(k):
                routes.append((_path([source, *junctions[:k + 1], *nodes]), (1 - share) ** k * share / 2))

    def up(r, c):
        return [junction(spec, x, c) for x in range(r - 1, -1, -1)] + [north(c)]

    def down(r, c):
        return [junction(spec, x, c) for x in range(r + 1, rows)] + [south(c)]

    def leftwards(r, c):
        return [junction(spec, r, x) for x in range(c - 1, -1, -1)] + [west(spec, r)]

    def rightwards(r, c):
        return [junction(spec, r, x) for x in range(c + 1, columns)] + [east(spec, r)]

    for r in range(rows):
        row = [junction(spec, r, c) for c in range(columns)]
        streets(west(spec, r), row, east(spec, r), lambda k: (up(r, k), down(r, k)))                # driving east
        streets(east(spec, r), row[::-1], west(spec, r), lambda k: (down(r, columns - 1 - k), up(r, columns - 1 - k)))
    for c in range(columns):
        column = [junction(spec, r, c) for r in range(rows)]
        streets(north(c), column, south(c), lambda k: (rightwards(k, c), leftwards(k, c)))          # driving south
        streets(south(c), column[::-1], north(c), lambda k: (leftwards(rows - 1 - k, c), rightwards(rows - 1 - k, c)))
    return routes


def _first_junction_routes(spec: NetworkSpec) -> list[tuple[str, ...]]:
    """West/east entries drive straight along their row. North/south entries
    drive straight along their column, or turn left/right at their first
    junction and then follow that row to the boundary (decision 0003).
    """
    path = _path
    routes = []
    for r in range(spec.rows):
        row = [junction(spec, r, c) for c in range(spec.columns)]
        routes.append(path([west(spec, r)] + row + [east(spec, r)]))
        routes.append(path([east(spec, r)] + row[::-1] + [west(spec, r)]))
    for c in range(spec.columns):
        column = [junction(spec, r, c) for r in range(spec.rows)]
        for source, sink, first_row, order in ((north(c), south(c), 0, column),
                                               (south(c), north(c), spec.rows - 1, column[::-1])):
            row = [junction(spec, first_row, k) for k in range(spec.columns)]
            routes.append(path([source] + order + [sink]))
            routes.append(path([source] + row[c:] + [east(spec, first_row)]))
            routes.append(path([source] + row[c::-1] + [west(spec, first_row)]))
    return routes


def road_flows(spec: NetworkSpec) -> dict[str, dict[str, float]]:
    """Road -> the road after its junction -> cars per car entering at every entry, in the long run."""
    flows: dict[str, dict[str, float]] = {}
    for route, weight in weighted_routes(spec):
        for road, following in zip(route, route[1:]):
            onward = flows.setdefault(road, {})
            onward[following] = onward.get(following, 0.0) + weight
    return flows


def turn_shares(spec: NetworkSpec) -> dict[str, dict[str, float]]:
    """Road -> the road after its junction -> the long-run share of vehicles that go there.

    Every entry is assumed equally busy and picks its routes as demand is drawn. This is what a traffic
    survey would measure; it says nothing about one run.
    """
    return {road: {following: flow / sum(onward.values()) for following, flow in onward.items()}
            for road, onward in road_flows(spec).items()}


def onward_lanes(spec: NetworkSpec) -> dict[tuple[str, str], dict[str, float]]:
    """(road, the road after its junction) -> lane of that next road -> the share of the cars making this
    turn that drive in that lane. With turn lanes, a car takes lane 1 if it turns left at the next junction;
    without them, or on a road that leaves the network, every lane counts alike."""
    lanes, result = spec.lanes_per_road, {}
    for route, weight in weighted_routes(spec):
        for i, (road, following) in enumerate(zip(route, route[1:])):
            target = result.setdefault((road, following), {})
            if spec.turn_lanes and i + 2 < len(route):
                lane = f"{following}_{1 if turn(spec, following, route[i + 2]) == 'left' else 0}"
                target[lane] = target.get(lane, 0.0) + weight
            else:
                for k in range(lanes):
                    target[f"{following}_{k}"] = target.get(f"{following}_{k}", 0.0) + weight / lanes
    return {key: {lane: flow / sum(target.values()) for lane, flow in sorted(target.items())} for key, target in result.items()}


def lane_shares(spec: NetworkSpec) -> dict[str, float]:
    """Every lane of every road -> the long-run share of the road's cars that use it.

    With turn lanes, lane 1 carries the cars that turn left at the road's junction and lane 0 the others;
    a road that leaves the network has no next turn, so its lanes count alike."""
    shares, onward = {}, turn_shares(spec)
    for a, b, _ in _edges(spec):
        road, lanes = f"{a}_{b}", spec.lanes_per_road
        if spec.turn_lanes and road in onward:
            left = sum(share for following, share in onward[road].items() if turn(spec, road, following) == "left")
            shares[f"{road}_0"], shares[f"{road}_1"] = 1 - left, left
        else:
            shares.update({f"{road}_{i}": 1 / lanes for i in range(lanes)})
    return shares


LAYOUT_FORMAT = "traffic-ai/network-layout@1"


def layout(spec: NetworkSpec) -> dict:
    """Drawing data for a generated network, from the same nodes and edges SUMO gets.

    Coordinates are SUMO's (metres, y pointing north). Every directed edge lists
    its lane ids (``{edge}_{index}``), which match TrafficObservation.lane_id.
    """
    nodes = [{"id": node_id, "x": x, "y": y, "kind": "signal" if kind == "traffic_light" else "boundary"}
             for node_id, x, y, kind in _nodes(spec)]
    where = {node["id"]: (node["x"], node["y"]) for node in nodes}
    edges = []
    for a, b, _priority in _edges(spec):
        (ax, ay), (bx, by) = where[a], where[b]
        edge_id = f"{a}_{b}"
        edges.append({"id": edge_id, "from": a, "to": b, "length_m": round(math.hypot(bx - ax, by - ay), 3),
                      "lanes": [f"{edge_id}_{i}" for i in range(spec.lanes_per_road)]})
    return {"format": LAYOUT_FORMAT, "network_id": spec.id, "rows": spec.rows, "columns": spec.columns,
            "lanes_per_direction": spec.lanes_per_road, "nodes": nodes, "edges": edges}
