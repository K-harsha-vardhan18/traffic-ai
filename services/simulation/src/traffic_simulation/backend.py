"""All SUMO process, network compilation, and TraCI calls live here."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import xml.etree.ElementTree as ET

from .baselines import settings_of, signal_program
from .network import junction_ids, onward_lanes, turn_shares, write_connections, write_plain_xml
from .rundir import write_json_atomic
from .scenario import CAR_FOLLOWING, demand_document, write_routes
from .sensors import place_detectors
from .vehicles import CAR


# SUMO's connection directions; "L" and "R" are slight turns. Turnarounds are never generated.
MOVEMENTS = {"s": "straight", "l": "left", "L": "left", "r": "right", "R": "right"}
# Read once per step for every incoming lane and signal through subscriptions: one round trip for all of
# them instead of one per value, which made a step on 12 junctions about 3 times slower (decision 0024).
LANE_VALUES = ("LAST_STEP_VEHICLE_ID_LIST", "LAST_STEP_VEHICLE_HALTING_NUMBER", "LAST_STEP_MEAN_SPEED", "VAR_WAITING_TIME",
               "LAST_STEP_OCCUPANCY")
SIGNAL_VALUES = ("TL_CURRENT_PHASE", "TL_RED_YELLOW_GREEN_STATE", "TL_NEXT_SWITCH", "TL_SPENT_DURATION")


def lane_facts(network, incoming):
    """Per incoming lane: its intersection, length, the incoming lanes that feed it, and the turns it may make
    at its own junction (decision 0024)."""
    fed_by = {lane.attrib["id"]: [] for lane, _ in incoming}
    turns = {lane: set() for lane in fed_by}
    for connection in network.findall("connection"):
        target, source = (f"{connection.get(road)}_{connection.get(lane)}" for road, lane in (("to", "toLane"), ("from", "fromLane")))
        if target in fed_by and source in fed_by:
            fed_by[target].append({"lane_id": source, "movement": MOVEMENTS[connection.get("dir")]})
        if source in turns and not connection.get("from").startswith(":"):
            turns[source].add(MOVEMENTS[connection.get("dir")])
    return {lane.attrib["id"]: {"intersection_id": edge.attrib["to"], "length_m": float(lane.attrib["length"]),
                                "fed_by": sorted(fed_by[lane.attrib["id"]], key=lambda feeder: feeder["lane_id"]),
                                "movements": sorted(turns[lane.attrib["id"]])}
            for lane, edge in sorted(incoming, key=lambda pair: pair[0].attrib["id"])}


def signal_facts(network, shares, lanes=None):
    """Per intersection: the phases of its signal program, and for every character of a phase's
    state the movement it controls (decision 0019). ``shares``: see ``network.turn_shares``;
    ``lanes``: see ``network.onward_lanes``, for turns that lead into several lanes (decision 0024)."""
    facts = {}
    for program in network.findall("tlLogic"):
        junction, movements = program.get("id"), {}
        for connection in network.findall("connection"):
            if connection.get("tl") == junction:
                movements[int(connection.get("linkIndex"))] = {
                    "lane_id": f"{connection.get('from')}_{connection.get('fromLane')}",
                    "exit_lane_id": f"{connection.get('to')}_{connection.get('toLane')}",
                    "movement": MOVEMENTS[connection.get("dir")],
                    "share": shares.get(connection.get("from"), {}).get(connection.get("to"), 0.0)
                             * (1.0 if lanes is None else lanes.get((connection.get("from"), connection.get("to")), {})
                                .get(f"{connection.get('to')}_{connection.get('toLane')}", 0.0))}
        if sorted(movements) != list(range(len(movements))):
            raise ValueError(f"{junction}: some characters of the signal state control no movement")
        # Shares are per road; a lane only has some of its road's movements.
        totals = {}
        for movement in movements.values():
            totals[movement["lane_id"]] = totals.get(movement["lane_id"], 0.0) + movement["share"]
        for movement in movements.values():
            total = totals[movement["lane_id"]]
            movement["share"] = movement["share"] / total if total else 0.0
        facts[junction] = {
            "phases": [{"state": p.get("state"), "duration_s": float(p.get("duration"))} for p in program.findall("phase")],
            "movements": [movements[index] for index in range(len(movements))]}
    return facts


def binary(name):
    found = shutil.which(name)
    if found:
        return found
    home = os.environ.get("SUMO_HOME")
    if home:
        candidate = Path(home) / "bin" / (name + (".exe" if os.name == "nt" else ""))
        if candidate.is_file():
            return str(candidate)
    raise FileNotFoundError(f"{name} not found; add SUMO bin to PATH or set SUMO_HOME")


class TraCIBackend:
    def __init__(self, directory, lane_data_period_s=None, tripinfo_output=False, fcd_output=False, detector_output=False,
                 unfinished_trips=False):
        self.directory = Path(directory)
        # Optional SUMO fcd.xml (every vehicle's lane, position and speed per step), written by
        # SUMO itself: an independent check of the queue extent (decision 0013).
        self.fcd_output = fcd_output
        # Optional SUMO e1.xml (its own one-minute statistics of every induction loop), to check
        # the sensor readings independently (decision 0014).
        self.detector_output = detector_output
        self.detectors = ()         # sensors.Detector, two per incoming lane
        self.signal_lanes = {}      # junction -> incoming lane of each character of its signal state
        self.lane_upstream = {}
        self.lane_facts = {}        # incoming lane -> fixed road facts (metadata.json, decision 0016)
        self.signal_facts = {}      # intersection -> phases and movements (metadata.json, decision 0019)
        self.lane_lengths = {}
        self.jam_spacing_m = None
        # Optional SUMO laneData output (lanedata.xml): SUMO's own per-lane counts, used to
        # check the KPI calculator independently (decision 0009).
        self.lane_data_period_s = lane_data_period_s
        # Optional SUMO tripinfo.xml (per-vehicle waiting time), also for checking KPIs.
        self.tripinfo_output = tripinfo_output
        # Also the vehicles that are still driving, or still waiting to enter, at the end (decision 0020).
        self.unfinished_trips = unfinished_trips
        self._lane_length = {}
        self._stop_line_odometer = {}
        self._route = {}            # routes do not change (no rerouting), so fetch once
        self._vehicle_length = {}
        self.connection = None
        self.process = None
        self.log = None
        self.lanes = {}
        self.phases = {}
        self.junctions = []

    def start(self, config):
        import traci
        from traci import constants as tc
        self.directory.mkdir(parents=True, exist_ok=True)
        spec = config.network
        self.step_length = config.step_length
        self.junctions = junction_ids(spec)
        nodes, edges = write_plain_xml(spec, self.directory)
        connections = write_connections(spec, self.directory)
        network = self.directory / "network.net.xml"
        command = [binary("netconvert"), "--node-files", str(nodes),
                   "--edge-files", str(edges), *(["--connection-files", str(connections)] if connections else []),
                   "--no-turnarounds", "true",
                   "--tls.default-type", "static", "--tls.green.time", "30",
                   "--tls.yellow.time", "3", "--tls.allred.time", "2", "--output-file", str(network)]
        actuated = signal_program(config.controller)
        if actuated:
            command[command.index("static")] = "actuated"
            command += ["--tls.min-dur", str(actuated["shortest_green_s"]), "--tls.max-dur", str(actuated["longest_green_s"])]
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        (self.directory / "netconvert.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        result.check_returncode()
        tree = ET.parse(network)
        if actuated:
            # netconvert has no option for the gap, so it goes into the signal programs afterwards.
            for program in tree.findall("tlLogic"):
                program.insert(0, ET.Element("param", key="max-gap", value=f"{actuated['longest_gap_s']:g}"))
            tree.write(network, encoding="utf-8", xml_declaration=True)
        incoming = [(lane, edge) for edge in tree.findall("edge") if edge.get("to") in set(self.junctions)
                    for lane in edge.findall("lane")]
        self.lanes = {lane.attrib["id"]: edge.attrib["to"] for lane, edge in incoming}
        # Where each incoming lane's road starts: a signal or a network entry (spillback, decision 0013).
        self.lane_upstream = {lane.attrib["id"]: edge.attrib["from"] for lane, edge in incoming}
        self.lane_facts = lane_facts(tree, incoming)
        self.signal_facts = signal_facts(tree, turn_shares(spec), onward_lanes(spec))
        phases = {tls.attrib["id"]: [p.attrib for p in tls.findall("phase")]
                  for tls in tree.findall("tlLogic")}
        expected_lanes = 4 * spec.lanes_per_road * spec.junction_count
        if set(phases) != set(self.junctions) or len(self.lanes) != expected_lanes:
            raise ValueError(f"Compiled network must have {spec.junction_count} signals and "
                             f"{expected_lanes} incoming lanes; got {len(phases)} and {len(self.lanes)}")
        self.phases = phases
        (self.directory / "phases.json").write_text(json.dumps(phases, indent=2), encoding="utf-8")
        write_routes(config, self.directory / "demand.rou.xml")
        # What the seed drew (decision 0012). It contains the future: for checks, never for control.
        write_json_atomic(self.directory / "demand.json", demand_document(config))
        root = ET.Element("configuration")
        inputs = ET.SubElement(root, "input")
        ET.SubElement(inputs, "net-file", value="network.net.xml")
        ET.SubElement(inputs, "route-files", value="demand.rou.xml")
        self.detectors = place_detectors(self.lanes, {lane.attrib["id"]: float(lane.attrib["length"]) for lane, _ in incoming})
        loops = ET.Element("additional")
        for detector in self.detectors:
            # "NUL" is SUMO's null device on every platform: readings come over TraCI.
            ET.SubElement(loops, "inductionLoop", id=detector.detector_id, lane=detector.lane_id,
                          pos=f"{detector.position_m:.2f}", period="60", file="e1.xml" if self.detector_output else "NUL")
        ET.ElementTree(loops).write(self.directory / "detectors.add.xml", encoding="utf-8", xml_declaration=True)
        additional_files = ["detectors.add.xml"]
        if self.lane_data_period_s:
            additional = ET.Element("additional")
            ET.SubElement(additional, "laneData", id="kpi_check", file="lanedata.xml",
                          period=f"{self.lane_data_period_s:g}", excludeEmpty="false")
            ET.ElementTree(additional).write(self.directory / "lanedata.add.xml", encoding="utf-8", xml_declaration=True)
            additional_files.append("lanedata.add.xml")
        ET.SubElement(inputs, "additional-files", value=",".join(additional_files))
        ET.ElementTree(root).write(self.directory / "run.sumocfg", encoding="utf-8", xml_declaration=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        command = [binary("sumo-gui" if config.gui else "sumo"), "-c", str(self.directory / "run.sumocfg"),
                   "--seed", str(config.seed), "--step-length", str(config.step_length),
                   "--remote-port", str(port), "--no-step-log", "true",
                   "--time-to-teleport", f"{config.time_to_teleport:g}"]
        if config.gui:
            command += ["--start", "true"]
        if config.car_following != CAR_FOLLOWING[0]:     # Krauss runs start SUMO exactly as before (decision 0026)
            command += ["--carfollow.model", config.car_following]
        if self.tripinfo_output:
            command += ["--tripinfo-output", str(self.directory / "tripinfo.xml")]
            if self.unfinished_trips:
                command += ["--tripinfo-output.write-unfinished", "true", "--tripinfo-output.write-undeparted", "true"]
        if self.fcd_output:
            # Full precision: FCD's default 2 decimals would round speeds across the 0.1 m/s halt threshold.
            command += ["--fcd-output", str(self.directory / "fcd.xml"), "--precision", "6"]
        self.log = (self.directory / "sumo.log").open("w", encoding="utf-8")
        try:
            self.process = subprocess.Popen(command, stdout=self.log, stderr=subprocess.STDOUT)
            self.connection = traci.connect(port=port, host="127.0.0.1", numRetries=10, proc=self.process)
            c = self.connection
            self.lane_lengths = {lane: c.lane.getLength(lane) for lane in sorted(self.lanes)}
            self._lane_length.update(self.lane_lengths)
            # Road storage is counted in standing cars, also with a vehicle mix (decisions 0013, 0015).
            self.jam_spacing_m = c.vehicletype.getLength(CAR) + c.vehicletype.getMinGap(CAR)
            self.signal_lanes = {j: list(c.trafficlight.getControlledLanes(j)) for j in self.junctions}
            for detector in self.detectors:
                c.inductionloop.subscribe(detector.detector_id, (tc.LAST_STEP_VEHICLE_DATA,))
            for lane in self.lanes:
                c.lane.subscribe(lane, tuple(getattr(tc, name) for name in LANE_VALUES))
            for junction in self.junctions:
                c.trafficlight.subscribe(junction, tuple(getattr(tc, name) for name in SIGNAL_VALUES))
            self.metadata = {"sumo_version": self.connection.getVersion(), "command": command,
                             "netconvert_version": subprocess.check_output([binary("netconvert"), "--version"], text=True),
                             # Fixed road facts, for forecasting (decision 0016).
                             "lanes": self.lane_facts,
                             # Phases and movements, for the queueing model (decision 0019).
                             "signals": self.signal_facts,
                             # What the controller ran with, also when these are the tuned values (decision 0020).
                             "controller_settings": settings_of(config.controller),
                             # The driving model of every vehicle (change 11, decision 0026).
                             "car_following": config.car_following}
        except BaseException:
            self.close()
            raise

    def step(self):
        from traci import constants as tc
        c = self.connection
        c.simulationStep()
        departed = list(c.simulation.getDepartedIDList())
        arrived = list(c.simulation.getArrivedIDList())
        # One subscription per vehicle, then one round trip per step for all of them
        # (individual getters per vehicle made runs about 3x slower).
        for vehicle in departed:
            c.vehicle.subscribe(vehicle, (tc.VAR_SPEED, tc.VAR_ROAD_ID, tc.VAR_LANEPOSITION,
                                          tc.VAR_DISTANCE, tc.VAR_ROUTE_INDEX))
            self._vehicle_length.setdefault(vehicle, c.vehicle.getLength(vehicle))   # fixed per vehicle
        state = c.vehicle.getAllSubscriptionResults()
        lane_values, signal_values = c.lane.getAllSubscriptionResults(), c.trafficlight.getAllSubscriptionResults()
        lanes = {}
        for lane in sorted(self.lanes):
            own = lane_values[lane]
            ids = list(own[tc.LAST_STEP_VEHICLE_ID_LIST])
            length = self._lane_length[lane]
            extent = 0.0
            for vehicle in ids:
                # Odometer reading at this lane's stop line, to tell later whether the
                # vehicle's back is still on the approach while it crosses the junction.
                values = state[vehicle]
                self._stop_line_odometer[vehicle] = values[tc.VAR_DISTANCE] + length - values[tc.VAR_LANEPOSITION]
                if values[tc.VAR_SPEED] < 0.1:              # SUMO's halting threshold
                    vehicle_length = self._vehicle_length.get(vehicle) or self._vehicle_length.setdefault(
                        vehicle, c.vehicle.getLength(vehicle))
                    # Stop line to this halted vehicle's back (decision 0013).
                    extent = max(extent, length - (values[tc.VAR_LANEPOSITION] - vehicle_length))
            lanes[lane] = {"vehicle_count": len(ids),
                           # Queue extent and lane length (spillback, decision 0013), metres.
                           "queue_extent_m": min(extent, length), "length_m": length,
                           "queue_length_vehicles": own[tc.LAST_STEP_VEHICLE_HALTING_NUMBER],
                           "mean_speed_mps": own[tc.LAST_STEP_MEAN_SPEED],
                           "waiting_time_s": own[tc.VAR_WAITING_TIME],
                           "occupancy_percent": own[tc.LAST_STEP_OCCUPANCY],
                           # Who is on the lane: arrivals, departures and per-vehicle delay (KPIs).
                           "vehicle_ids": ids}
        halted, in_junction = [], {}
        signalized = set(self.junctions)
        for vehicle, values in state.items():
            if values[tc.VAR_SPEED] < 0.1:                 # SUMO's halting threshold
                halted.append(vehicle)
            road = values[tc.VAR_ROAD_ID]
            # Internal edges are ":<junction>_<n>". While crossing, the route index still
            # points at the approach the vehicle came from (decision 0009).
            if road.startswith(":") and road[1:].rsplit("_", 1)[0] in signalized:
                route = self._route.get(vehicle) or self._route.setdefault(vehicle, c.vehicle.getRoute(vehicle))
                length = self._vehicle_length.get(vehicle) or self._vehicle_length.setdefault(vehicle, c.vehicle.getLength(vehicle))
                past_stop_line = values[tc.VAR_DISTANCE] - self._stop_line_odometer.get(vehicle, float("-inf"))
                in_junction[vehicle] = {"approach": route[values[tc.VAR_ROUTE_INDEX]],
                                        "back_on_approach": past_stop_line < length}
        detectors, now = {}, c.simulation.getTime()
        for detector_id, values in c.inductionloop.getAllSubscriptionResults().items():
            # (vehicle id, length, entry time, leave time or -1, type) of every vehicle that touched
            # the loop in this step. Ids and lengths stay here: a real loop reports neither.
            touched = values[tc.LAST_STEP_VEHICLE_DATA]
            # Not LAST_STEP_OCCUPANCY: in SUMO 1.28 it is 0 in the step in which a vehicle that was
            # already on the loop leaves it. This sum equals SUMO's own e1.xml statistics.
            covered = sum((left if left >= 0 else now) - max(entered, now - self.step_length)
                          for _, _, entered, left, _ in touched)
            detectors[detector_id] = {
                "passed_speeds_mps": [length / max(left - entered, 1e-3) for _, length, entered, left, _ in touched if left >= 0],
                "occupancy_percent": min(100.0, max(0.0, 100 * covered / self.step_length))}
        for vehicle in arrived:
            for cache in (self._stop_line_odometer, self._route, self._vehicle_length):
                cache.pop(vehicle, None)
        return {"time": c.simulation.getTime(), "departed": departed,
                "arrived": arrived,
                "teleport_started_ids": list(c.simulation.getStartingTeleportIDList()),
                "colliding_vehicle_ids": list(c.simulation.getCollidingVehiclesIDList()),
                "signals": {j: {"phase": signal_values[j][tc.TL_CURRENT_PHASE], "state": signal_values[j][tc.TL_RED_YELLOW_GREEN_STATE],
                                "next_switch": signal_values[j][tc.TL_NEXT_SWITCH],
                                "spent": signal_values[j][tc.TL_SPENT_DURATION]} for j in self.junctions},
                "lanes": lanes,
                # Raw sensor readings of this step (decision 0014).
                "detectors": detectors,
                "halted_vehicle_ids": halted,
                # Vehicles inside a signalized junction: the approach (edge id) they came from and
                # whether their back is still on it (SUMO then still counts them on that lane).
                "junction_vehicles": in_junction}

    def apply(self, commands):
        """Send already-validated controller commands to SUMO."""
        for command in commands:
            self.connection.trafficlight.setPhaseDuration(command.intersection_id, command.remaining_s)

    def close(self):
        try:
            if self.connection is not None:
                self.connection.close(False)
        finally:
            self.connection = None
            try:
                if self.process is not None:
                    try:
                        self.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.process.terminate()
                        try:
                            self.process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            self.process.kill()
                            self.process.wait(timeout=5)
            finally:
                self.process = None
                if self.log is not None:
                    self.log.close()
                    self.log = None
