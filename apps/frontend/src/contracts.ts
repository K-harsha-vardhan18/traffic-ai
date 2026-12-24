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

/** ForecastReport 1.0.0: predicted and real arrivals per horizon and lane (decision 0018) */
export interface ForecastReport {
  schema_version: '1.0.0';
  run_id: string;
  model_version: string;
  simulation_time_s: number;
  range_percent: number;
  traffic: 'unseen' | 'training' | 'other';
  issued_at_s: number[];
  horizons: {
    horizon_s: number;
    scores: {                      // null until a forecast can be checked
      forecasts: number;
      mean_arrivals: number;
      model_error: number;
      last_period_error: number;
      average_5min_error: number;
      bias: number;
      inside_range_percent: number;
    } | null;
    lanes: {                       // every list has one value per entry of issued_at_s
      lane_id: string;
      intersection_id: string;
      expected: number[];
      low: number[];
      high: number[];
      actual: (number | null)[];   // null until the horizon has passed
    }[];
  }[];
}

/** SimulationCommand 1.1.0 */
export type CommandAction = 'start' | 'pause' | 'resume' | 'stop';

/** TrafficKpis 1.0.0: KPIs per lane, approach, intersection and network over windows (decisions 0009, 0010) */
export interface TrafficKpis {
  schema_version: '1.0.0';
  run_id: string;
  simulation_time_s: number;
  window_s: number;
  step_length_s: number;
  windows: KpiWindow[];
  still_on_approach: number;
}

export interface KpiWindow {
  index: number;
  start_s: number;
  end_s: number;
  duration_s: number;
  partial: boolean;
  lanes: {
    lane_id: string;
    intersection_id: string;
    arrivals: number;
    departures: number;
    teleported: number;
    arrival_rate_vph: number;
    departure_rate_vph: number;
    halted_vehicle_s: number;
    mean_queue_vehicles: number;
    max_queue_vehicles: number;
  }[];
  approaches: KpiApproach[];
  intersections: KpiIntersection[];
  network: {
    approach_arrivals: number;
    approach_departures: number;
    throughput_vph: number;
    mean_delay_s: number | null;
    mean_queue_vehicles: number;
  };
}

export interface KpiApproach {
  approach_id: string;
  intersection_id: string;
  arrivals: number;
  departures: number;
  teleported: number;
  arrival_rate_vph: number;
  departure_rate_vph: number;
  halted_vehicle_s: number;
  mean_delay_s: number | null;   // null when no vehicle cleared the approach in the window
  delayed_vehicles: number;
  mean_queue_vehicles: number;
  max_queue_vehicles: number;
}

export interface KpiIntersection {
  intersection_id: string;
  arrivals: number;
  departures: number;
  arrival_rate_vph: number;
  throughput_vph: number;
  mean_delay_s: number | null;
  mean_queue_vehicles: number;
  max_queue_vehicles: number;
}

/** One round of "Beat the AI" (GameRound 1.0.0, decision 0027). */
export type GameStatus = 'ready' | 'running' | 'completed' | 'abandoned' | 'failed';
export type GameSide = 'player' | 'ai';
export type GameAction = 'end_green' | 'abandon';
export type SignalColour = 'green' | 'yellow' | 'red';
export type Road = 'north' | 'east' | 'south' | 'west';

export interface GameSideResult { total_delay_s: number; cars: number; cars_finished: number }
export interface GameResult { winner: GameSide | 'draw'; player: GameSideResult; ai: GameSideResult }

export interface GameRound {
  schema_version: '1.0.0';
  game_id: string;
  round_number: number;
  speed: 1 | 2;
  duration_s: number;
  status: GameStatus;
  forecast_model: string | null;
  result: GameResult | null;
}

export interface GameCar {
  car_id: string;
  x_m: number;          // front of the car, east of the middle of the junction
  y_m: number;          // north of it
  heading_deg: number;  // clockwise from north
  length_m: number;
  type: 'car' | 'truck' | 'bus';
}

/** One side after a simulated second (GameUpdate 1.0.0, decision 0027). */
export interface GameUpdate {
  schema_version: '1.0.0';
  game_id: string;
  side: GameSide;
  sequence: number;
  status: GameStatus;
  time_s: number;
  duration_s: number;
  signals: Record<Road, SignalColour>;
  green_s: number | null;
  delay_s: Record<GameSide, number>;
  waiting_to_enter: number;
  cars: GameCar[];
}

export type GameReplay = Record<GameSide, GameUpdate[]>;
