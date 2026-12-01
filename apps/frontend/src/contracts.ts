// Hand-written mirrors of the shared JSON Schemas in packages/contracts/schemas.
// The schemas are authoritative; keep these in step when a schema version changes.

export type RunStatus = 'created' | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled';

/** SimulationRun 1.1.0 */
export interface SimulationRun {
  schema_version: '1.1.0';
  run_id: string;
  scenario_id: string;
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
