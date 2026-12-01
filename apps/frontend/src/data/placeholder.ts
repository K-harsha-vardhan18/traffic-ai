// SYNTHETIC data for the dashboard shell (plan step 10); see the _note in placeholder.json.
// tests/frontend-placeholder.test.mjs checks the contract-shaped parts against the schemas.
import type { SimulationRun, TrafficObservation } from '../contracts';
import raw from './placeholder.json';

/** UI-only until live signal data arrives (step 12). One character per signal link, as in SUMO. */
export interface SignalSnapshot {
  intersection_id: string;
  phase: number;
  state: string;
  time_in_phase_s: number;
  remaining_s: number;
}

export interface RunSummary {
  simulation_time_s: number;
  departed_vehicles: number;
  completed_vehicles: number;
  average_completed_waiting_time_s: number;
  teleports_started: number;
  colliding_vehicles: number;
}

export type QueuePoint = { simulation_time_s: number } & Record<string, number>;

export interface DashboardData {
  synthetic: true;
  run: SimulationRun;
  recentRuns: SimulationRun[];
  observations: TrafficObservation[];
  signals: SignalSnapshot[];
  summary: RunSummary;
  queueHistory: QueuePoint[];
}

export const placeholder: DashboardData = {
  synthetic: true,
  run: raw.run as SimulationRun,
  recentRuns: raw.recentRuns as SimulationRun[],
  observations: raw.observations as TrafficObservation[],
  signals: raw.signals,
  summary: raw.summary,
  queueHistory: raw.queueHistory as QueuePoint[],
};

export const intersectionIds = [...new Set(placeholder.observations.map((o) => o.intersection_id))].sort();
