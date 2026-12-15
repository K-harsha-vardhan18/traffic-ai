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

    @property
    def junction_count(self) -> int:
        return self.rows * self.columns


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
                                      "numLanes": str(spec.lanes_per_direction),
                                      "speed": _num(spec.speed_mps), "priority": str(priority)})
    paths = []
    for root, suffix in ((nodes, "nod"), (edges, "edg")):
        ET.indent(root)
        path = directory / f"{stem}.{suffix}.xml"
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
        paths.append(path)
    return paths[0], paths[1]


def route_choices(spec: NetworkSpec) -> list[tuple[str, ...]]:
    """Routes as edge-id tuples; each starts at a boundary entry edge.

    West/east entries drive straight along their row. North/south entries
    drive straight along their column, or turn left/right at their first
    junction and then follow that row to the boundary.
    """
    def path(nodes):
        return tuple(f"{a}_{b}" for a, b in zip(nodes, nodes[1:]))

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


def turn_shares(spec: NetworkSpec) -> dict[str, dict[str, float]]:
    """Road -> the road after its junction -> the long-run share of vehicles that go there.

    Every entry is assumed equally busy and picks each of its routes equally often, which is how
    demand is drawn. This is what a traffic survey would measure; it says nothing about one run.
    """
    routes = route_choices(spec)
    per_entry: dict[str, int] = {}
    for route in routes:
        per_entry[route[0]] = per_entry.get(route[0], 0) + 1
    flows: dict[str, dict[str, float]] = {}
    for route in routes:
        for road, following in zip(route, route[1:]):
            onward = flows.setdefault(road, {})
            onward[following] = onward.get(following, 0.0) + 1 / per_entry[route[0]]
    return {road: {following: flow / sum(onward.values()) for following, flow in onward.items()}
            for road, onward in flows.items()}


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
                      "lanes": [f"{edge_id}_{i}" for i in range(spec.lanes_per_direction)]})
    return {"format": LAYOUT_FORMAT, "network_id": spec.id, "rows": spec.rows, "columns": spec.columns,
            "lanes_per_direction": spec.lanes_per_direction, "nodes": nodes, "edges": edges}
