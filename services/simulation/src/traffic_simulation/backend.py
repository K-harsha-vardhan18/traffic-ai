"""All SUMO process, network compilation, and TraCI calls live here."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import xml.etree.ElementTree as ET

from .network import junction_ids, write_plain_xml
from .scenario import write_routes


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
    def __init__(self, directory):
        self.directory = Path(directory)
        self.connection = None
        self.process = None
        self.log = None
        self.lanes = {}
        self.phases = {}
        self.junctions = []

    def start(self, config):
        import traci
        self.directory.mkdir(parents=True, exist_ok=True)
        spec = config.network
        self.junctions = junction_ids(spec)
        nodes, edges = write_plain_xml(spec, self.directory)
        network = self.directory / "network.net.xml"
        command = [binary("netconvert"), "--node-files", str(nodes),
                   "--edge-files", str(edges), "--no-turnarounds", "true",
                   "--tls.default-type", "static", "--tls.green.time", "30",
                   "--tls.yellow.time", "3", "--tls.allred.time", "2", "--output-file", str(network)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        (self.directory / "netconvert.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        result.check_returncode()
        tree = ET.parse(network)
        self.lanes = {lane.attrib["id"]: edge.attrib["to"]
                      for edge in tree.findall("edge") if edge.get("to") in set(self.junctions)
                      for lane in edge.findall("lane")}
        phases = {tls.attrib["id"]: [p.attrib for p in tls.findall("phase")]
                  for tls in tree.findall("tlLogic")}
        expected_lanes = 4 * spec.lanes_per_direction * spec.junction_count
        if set(phases) != set(self.junctions) or len(self.lanes) != expected_lanes:
            raise ValueError(f"Compiled network must have {spec.junction_count} signals and "
                             f"{expected_lanes} incoming lanes; got {len(phases)} and {len(self.lanes)}")
        self.phases = phases
        (self.directory / "phases.json").write_text(json.dumps(phases, indent=2), encoding="utf-8")
        write_routes(config, self.directory / "demand.rou.xml")
        root = ET.Element("configuration")
        inputs = ET.SubElement(root, "input")
        ET.SubElement(inputs, "net-file", value="network.net.xml")
        ET.SubElement(inputs, "route-files", value="demand.rou.xml")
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
        self.log = (self.directory / "sumo.log").open("w", encoding="utf-8")
        try:
            self.process = subprocess.Popen(command, stdout=self.log, stderr=subprocess.STDOUT)
            self.connection = traci.connect(port=port, host="127.0.0.1", numRetries=10, proc=self.process)
            self.metadata = {"sumo_version": self.connection.getVersion(), "command": command,
                             "netconvert_version": subprocess.check_output([binary("netconvert"), "--version"], text=True)}
        except BaseException:
            self.close()
            raise

    def step(self):
        c = self.connection
        c.simulationStep()
        return {"time": c.simulation.getTime(), "departed": list(c.simulation.getDepartedIDList()),
                "arrived": list(c.simulation.getArrivedIDList()),
                "teleport_started_ids": list(c.simulation.getStartingTeleportIDList()),
                "colliding_vehicle_ids": list(c.simulation.getCollidingVehiclesIDList()),
                "signals": {j: {"phase": c.trafficlight.getPhase(j), "state": c.trafficlight.getRedYellowGreenState(j),
                                "next_switch": c.trafficlight.getNextSwitch(j),
                                "spent": c.trafficlight.getSpentDuration(j)} for j in self.junctions},
                "lanes": {lane: {"vehicle_count": c.lane.getLastStepVehicleNumber(lane),
                                  "queue_length_vehicles": c.lane.getLastStepHaltingNumber(lane),
                                  "mean_speed_mps": c.lane.getLastStepMeanSpeed(lane),
                                  "waiting_time_s": c.lane.getWaitingTime(lane),
                                  "occupancy_percent": c.lane.getLastStepOccupancy(lane)} for lane in sorted(self.lanes)},
                "halted_vehicle_ids": [v for v in c.vehicle.getIDList() if c.vehicle.getSpeed(v) < 0.1]}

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
