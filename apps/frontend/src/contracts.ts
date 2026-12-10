// Hand-written mirrors of the shared JSON Schemas in packages/contracts/schemas.
// The schemas are authoritative; keep these in step when a schema version changes.

export type RunStatus = 'created' | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled';

/** SimulationRun 1.2.0 */
export interface SimulationRun {
  schema_version: '1.2.0';
  run_id: string;
  scenario_id: string;
  controller_type: string;   // registered controller name (decision 0008)
  seed: number;
  duration_s: number;
  step_length_s: number;
  status: RunStatus;
}

/** TrafficObservation 1.0.0 (one lane, one interval) */
export interface TrafficObservation {
  schema_version: '1.0.0';
  run_id: string;
  observation_id: string;
  intersection_id: string;
  lane_id: string;
  simulation_time_s: number;
  interval_s: number;
  vehicle_count: number;
  queue_length_vehicles: number;
  mean_speed_mps: number;
}

/** SimulationUpdate 1.0.0: whole-network snapshot from the live WebSocket and updates.jsonl (decision 0007) */
export interface SimulationUpdate {
  schema_version: '1.0.0';
  run_id: string;
  sequence: number;
  status: RunStatus;
  step: number;
  simulation_time_s: number;
  intersections: {
    intersection_id: string;
    phase_index: number;
    signal_state: string;
    time_in_phase_s: number;
    remaining_s: number;
  }[];
  lanes: {
    lane_id: string;
    intersection_id: string;
    vehicle_count: number;
    queue_length_vehicles: number;
    mean_speed_mps: number;
  }[];
  totals: {
    departed_vehicles: number;
    completed_vehicles: number;
    average_completed_waiting_time_s: number | null;
    teleports_started: number;
    colliding_vehicles: number;
  };
}

/** ScenarioCatalog 1.0.0: registered scenarios and controllers (GET /v1/scenarios, decision 0008) */
export interface ScenarioCatalog {
  schema_version: '1.0.0';
  scenarios: {
    scenario_id: string;
    description: string;
    network_id: string;
    intersections: number;
    demand_vph_per_entry: number;
    seed: number;
    duration_s: number;
    step_length_s: number;
    controller_type: string;
  }[];
  controllers: { controller_type: string; description: string }[];
}

/** SimulationCommand 1.1.0 */
export type CommandAction = 'start' | 'pause' | 'resume' | 'stop';
