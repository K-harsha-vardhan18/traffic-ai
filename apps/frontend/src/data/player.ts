// The player of the browser demo (plan step 29, decision 0028): where a recording is right now.
// Tested by tests/frontend-demo.test.mjs, so imports must stay type-only.
import type { SimulationUpdate } from '../contracts';
import type { QueuePoint } from './placeholder';

export const SPEEDS = [1, 5, 10, 20, 60];
export const HISTORY_POINTS = 360;

export interface Position {
  timeS: number;
  endS: number;
  playing: boolean;
  speed: number;       // simulated seconds per second
}

/** After `elapsedMs` of real time. A page that was asleep goes on where it was, without a jump. */
export function advance(position: Position, elapsedMs: number): Position {
  if (!position.playing) return position;
  const timeS = Math.min(position.endS, position.timeS + (position.speed * Math.min(1000, Math.max(0, elapsedMs))) / 1000);
  return { ...position, timeS, playing: timeS < position.endS };
}

/** Play starts again from the beginning once the end was reached. */
export function toggle(position: Position): Position {
  const atEnd = position.timeS >= position.endS;
  return { ...position, playing: !position.playing, timeS: !position.playing && atEnd ? 0 : position.timeS };
}

export function seek(position: Position, timeS: number): Position {
  const to = Math.min(position.endS, Math.max(0, timeS));
  return { ...position, timeS: to, playing: position.playing && to < position.endS };
}

/** The latest update at that time; the first one before any. `updates` are in order of time. */
export function indexAt(updates: Pick<SimulationUpdate, 'simulation_time_s'>[], timeS: number): number {
  let low = 0; let high = updates.length - 1;
  while (low < high) {
    const middle = Math.ceil((low + high) / 2);
    if (updates[middle].simulation_time_s <= timeS) low = middle; else high = middle - 1;
  }
  return Math.max(0, low);
}

/** Total queue per intersection for every update, so that any moment has its history at once. */
export function queuePoints(updates: SimulationUpdate[]): QueuePoint[] {
  return updates.map((update) => {
    const point: QueuePoint = { simulation_time_s: update.simulation_time_s };
    for (const lane of update.lanes) point[lane.intersection_id] = (point[lane.intersection_id] ?? 0) + lane.queue_length_vehicles;
    return point;
  });
}

export const historyAt = (points: QueuePoint[], index: number) => points.slice(Math.max(0, index + 1 - HISTORY_POINTS), index + 1);

/** The run in the address, or the first recording. */
export function pickRun<T extends { run_id: string }>(runs: T[], wanted: string | null): T {
  return runs.find((run) => run.run_id === wanted?.trim()) ?? runs[0];
}
