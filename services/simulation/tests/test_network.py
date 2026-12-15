"""Code-generated grid networks: golden corridor, topology, routes, and real SUMO runs."""
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from traffic_simulation.backend import TraCIBackend, binary
from traffic_simulation.network import LAYOUT_FORMAT, NetworkSpec, junction_ids, layout, route_choices, turn_shares, write_plain_xml
from traffic_simulation.observations import validator
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import load_scenario

RUN = "00000000-0000-4000-8000-000000000001"
FIXTURES = Path(__file__).parent / "fixtures"
HAS_SCHEMA = importlib.util.find_spec("jsonschema") is not None
SHAPES = [(1, 1), (1, 3), (2, 2), (3, 4), (4, 3), (2, 5)]


def normalized(path):
    return Path(path).read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n")


def generate(spec):
    with tempfile.TemporaryDirectory() as d:
        nod, edg = write_plain_xml(spec, Path(d))
        nodes = {n.get("id"): n.attrib for n in ET.parse(nod).getroot()}
        edges = {e.get("id"): e.attrib for e in ET.parse(edg).getroot()}
    return nodes, edges


class GeneratorTests(unittest.TestCase):
    def test_corridor_matches_original_hand_written_files(self):
        # The generator replaced hand-drawn XML; 1 x 3 must stay byte-identical.
        with tempfile.TemporaryDirectory() as d:
            nod, edg = write_plain_xml(NetworkSpec(), Path(d))
            self.assertEqual(normalized(nod), normalized(FIXTURES / "corridor-3.nod.xml"))
            self.assertEqual(normalized(edg), normalized(FIXTURES / "corridor-3.edg.xml"))

    def test_topology_for_many_shapes(self):
        for rows, columns in SHAPES:
            with self.subTest(rows=rows, columns=columns):
                spec = NetworkSpec(id="t", rows=rows, columns=columns)
                nodes, edges = generate(spec)
                signals = [n for n, a in nodes.items() if a["type"] == "traffic_light"]
                self.assertEqual(sorted(signals), sorted(junction_ids(spec)))
                self.assertEqual(len(signals), rows * columns)
                self.assertEqual(len(nodes), rows * columns + 2 * rows + 2 * columns)
                positions = {(a["x"], a["y"]) for a in nodes.values()}
                self.assertEqual(len(positions), len(nodes), "node positions must be distinct")
                for j in signals:   # every junction has 4 incoming and 4 outgoing roads
                    self.assertEqual(sum(e["to"] == j for e in edges.values()), 4)
                    self.assertEqual(sum(e["from"] == j for e in edges.values()), 4)
                for edge in edges.values():
                    self.assertIn(edge["from"], nodes)
                    self.assertIn(edge["to"], nodes)
                    self.assertIn(f"{edge['to']}_{edge['from']}", edges, "every road is two-way")

    def test_routes_are_connected_and_start_and_end_at_boundaries(self):
        for rows, columns in SHAPES:
            with self.subTest(rows=rows, columns=columns):
                spec = NetworkSpec(id="t", rows=rows, columns=columns)
                nodes, edges = generate(spec)
                boundary = {n for n, a in nodes.items() if a["type"] == "priority"}
                routes = route_choices(spec)
                self.assertEqual(len(routes), 2 * rows + 6 * columns)
                self.assertEqual(len(set(routes)), len(routes))
                for route in routes:
                    self.assertIn(edges[route[0]]["from"], boundary)
                    self.assertIn(edges[route[-1]]["to"], boundary)
                    for a, b in zip(route, route[1:]):
                        self.assertEqual(edges[a]["to"], edges[b]["from"])
                        self.assertNotEqual(edges[a]["from"], edges[b]["to"], "no U-turns")
                entries = {route[0] for route in routes}
                self.assertEqual(len(entries), 2 * rows + 2 * columns)

    def test_turn_shares(self):
        shares = turn_shares(NetworkSpec())
        self.assertEqual(shares["W_J1"], {"J1_J2": 1})
        self.assertEqual(shares["J1_J2"], {"J2_J3": 1})
        self.assertEqual({road: round(share, 6) for road, share in shares["N2_J2"].items()},
                         {"J2_S2": .333333, "J2_J3": .333333, "J2_J1": .333333})
        # A road between junctions that carries both through and turning cars, in a grid.
        for spec in (NetworkSpec(), NetworkSpec(rows=3, columns=4), NetworkSpec(rows=1, columns=1)):
            for road, onward in turn_shares(spec).items():
                self.assertAlmostEqual(sum(onward.values()), 1, msg=road)
                self.assertTrue(all(following.startswith(road.split("_")[1] + "_") for following in onward))

    def test_parameters_reach_the_xml(self):
        spec = NetworkSpec(id="t", rows=2, columns=2, spacing_m=150, arm_length_m=100,
                           boundary_length_m=80, lanes_per_direction=2, speed_mps=11)
        nodes, edges = generate(spec)
        self.assertEqual((nodes["J4"]["x"], nodes["J4"]["y"]), ("150", "-150"))
        self.assertEqual(nodes["W1"]["x"], "-80")
        self.assertEqual(nodes["S2"]["y"], "-250")
        self.assertTrue(all(e["numLanes"] == "2" and e["speed"] == "11" for e in edges.values()))

    def test_invalid_specs(self):
        for kwargs in [{"rows": 0}, {"columns": -1}, {"rows": 1.5}, {"rows": True}, {"lanes_per_direction": 0},
                       {"spacing_m": 0}, {"speed_mps": float("nan")}, {"id": ""}, {"rows": 21, "columns": 20}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                NetworkSpec(**kwargs)


class LayoutTests(unittest.TestCase):
    """The dashboard's drawing data comes from the same nodes and edges SUMO gets."""

    def test_layout_matches_the_plain_xml(self):
        for spec in (NetworkSpec(), NetworkSpec(id="grid-3x4", rows=3, columns=4), NetworkSpec(lanes_per_direction=2)):
            with self.subTest(spec=spec.id), tempfile.TemporaryDirectory() as directory:
                nod, edg = write_plain_xml(spec, Path(directory))
                drawn = layout(spec)
                xml_nodes = {n.get("id"): (float(n.get("x")), float(n.get("y")), n.get("type"))
                             for n in ET.parse(nod).getroot()}
                self.assertEqual({n["id"]: (n["x"], n["y"], "traffic_light" if n["kind"] == "signal" else "priority")
                                  for n in drawn["nodes"]}, xml_nodes)
                xml_edges = {e.get("id"): (e.get("from"), e.get("to"), int(e.get("numLanes")))
                             for e in ET.parse(edg).getroot()}
                self.assertEqual({e["id"]: (e["from"], e["to"], len(e["lanes"])) for e in drawn["edges"]}, xml_edges)
                self.assertEqual(drawn["format"], LAYOUT_FORMAT)
                self.assertEqual(sum(n["kind"] == "signal" for n in drawn["nodes"]), spec.junction_count)
                for edge in drawn["edges"]:
                    self.assertEqual(edge["lanes"], [f"{edge['id']}_{i}" for i in range(spec.lanes_per_direction)])
                    self.assertGreater(edge["length_m"], 0)


class SumoNetworkTests(unittest.TestCase):
    def setUp(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if not HAS_SCHEMA or importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")

    def run_network(self, spec, duration=180):
        config = replace(load_scenario("low", duration=duration), network=spec, scenario_id=f"test-{spec.id}")
        with tempfile.TemporaryDirectory() as directory:
            rows, diagnostics = [], []
            backend = TraCIBackend(directory)
            runner = Runner(config, backend, validator(), rows.append, diagnostics.append, run_id=RUN)
            try:
                runner.start()
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
            phases = json.loads((Path(directory) / "phases.json").read_text(encoding="utf-8"))
        return runner, backend, rows, diagnostics, phases

    def test_twelve_intersection_grid_runs(self):
        spec = NetworkSpec(id="grid-3x4", rows=3, columns=4)
        runner, backend, rows, diagnostics, phases = self.run_network(spec)
        self.assertEqual(runner.state, "completed", runner.error)
        self.assertEqual(sorted(phases), sorted(junction_ids(spec)))
        self.assertEqual(len(backend.lanes), 48)
        self.assertEqual(len(rows), 48 * 180)
        self.assertEqual({r["intersection_id"] for r in rows}, set(junction_ids(spec)))
        busy = {r["intersection_id"] for r in rows if r["vehicle_count"] > 0}
        self.assertEqual(busy, set(junction_ids(spec)), "vehicles must reach every intersection")
        self.assertGreater(runner.arrived, 0)
        self.assertEqual(set(diagnostics[-1]["signals"]), set(junction_ids(spec)))
        self.assertEqual(runner.summary()["teleports_started"], 0)

    def test_layout_lanes_are_the_lanes_sumo_reports(self):
        """Every lane the runner observes is drawn on an edge that ends at its intersection."""
        for spec in (NetworkSpec(), NetworkSpec(id="grid-3x4", rows=3, columns=4), NetworkSpec(id="c2", lanes_per_direction=2)):
            with self.subTest(spec=spec.id):
                runner, backend, _, _, _ = self.run_network(spec, duration=2)
                self.assertEqual(runner.state, "completed", runner.error)
                drawn = {lane: edge["to"] for edge in layout(spec)["edges"] for lane in edge["lanes"]}
                for lane, intersection in backend.lanes.items():
                    self.assertEqual(drawn.get(lane), intersection, lane)

    def test_multi_lane_corridor_runs(self):
        spec = NetworkSpec(id="corridor-3-2lane", lanes_per_direction=2)
        runner, backend, rows, _, _ = self.run_network(spec, duration=60)
        self.assertEqual(runner.state, "completed", runner.error)
        self.assertEqual(len(backend.lanes), 24)
        self.assertEqual(len(rows), 24 * 60)


if __name__ == "__main__":
    unittest.main()
