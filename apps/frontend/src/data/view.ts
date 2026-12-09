// What the dashboard pages render, from either the synthetic placeholder or a live run.
import type { RunStatus } from '../contracts';
import type { LiveState } from '../live/useLiveRun';
import { placeholder, type QueuePoint, type SignalSnapshot } from './placeholder';

export interface LaneView {
  lane_id: string;
  intersection_id: string;
  vehicle_count: number;
  queue_length_vehicles: number;
  mean_speed_mps: number;
}

export interface DashboardView {
  source: 'placeholder' | 'live';
  runId: string;
  scenarioId: string | null;
  seed: number | null;
  durationS: number | null;
  status: RunStatus;
  simulationTimeS: number;
  lanes: LaneView[];
  signals: SignalSnapshot[];
  totals: { departed: number; completed: number; avgWaitS: number | null; teleports: number; collisions: number };
  queueHistory: QueuePoint[];
  intersectionIds: string[];
}

const byNumber = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

export function placeholderView(): DashboardView {
  const { run, observations, signals, summary, queueHistory } = placeholder;
  return {
    source: 'placeholder',
    runId: run.run_id,
    scenarioId: run.scenario_id,
    seed: run.seed,
    durationS: run.duration_s,
    status: run.status,
    simulationTimeS: summary.simulation_time_s,
    lanes: observations,
    signals,
    totals: {
      departed: summary.departed_vehicles, completed: summary.completed_vehicles,
      avgWaitS: summary.average_completed_waiting_time_s,
      teleports: summary.teleports_started, collisions: summary.colliding_vehicles,
    },
    queueHistory,
    intersectionIds: [...new Set(observations.map((o) => o.intersection_id))].sort(byNumber),
  };
}

/** The live view once at least one update has arrived; null before that. */
export function liveView(live: LiveState): DashboardView | null {
  const update = live.update;
  if (!update) return null;
  return {
    source: 'live',
    runId: update.run_id,
    scenarioId: live.run?.scenario_id ?? null,
    seed: live.run?.seed ?? null,
    durationS: live.run?.duration_s ?? null,
    status: update.status,
    simulationTimeS: update.simulation_time_s,
    lanes: update.lanes,
    signals: update.intersections.map((i) => ({
      intersection_id: i.intersection_id, phase: i.phase_index, state: i.signal_state,
      time_in_phase_s: i.time_in_phase_s, remaining_s: i.remaining_s,
    })),
    totals: {
      departed: update.totals.departed_vehicles, completed: update.totals.completed_vehicles,
      avgWaitS: update.totals.average_completed_waiting_time_s,
      teleports: update.totals.teleports_started, collisions: update.totals.colliding_vehicles,
    },
    queueHistory: live.history,
    intersectionIds: update.intersections.map((i) => i.intersection_id).sort(byNumber),
  };
}
