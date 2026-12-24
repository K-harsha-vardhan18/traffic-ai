// Which recording is open and where it is: shared by the header and every page.
import { useEffect, useSyncExternalStore } from 'react';
import type { SimulationRun, SimulationUpdate } from '../contracts';
import { advance, historyAt, indexAt, queuePoints, seek, toggle, type Position } from '../data/player';
import type { QueuePoint } from '../data/placeholder';
import type { LiveState } from '../live/useLiveRun';
import { fetchUpdates, runs } from './files';

const START_S = 600;           // the first recording opens here, with traffic on the roads
const TICK_MS = 100;
const NOTHING: LiveState = { phase: 'connecting', run: null, update: null, history: [], message: null };

let open: { run: SimulationRun; updates: SimulationUpdate[]; points: QueuePoint[] } | null = null;
let wanted: string | null = null;
let position: Position = {
  timeS: START_S, endS: START_S, speed: 10,
  playing: typeof window !== 'undefined' && !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
};
let live: LiveState = NOTHING;
let shown = -1;
const listeners = new Set<() => void>();

function publish(next: Position) {
  position = next;
  if (open) {
    const index = indexAt(open.updates, position.timeS);
    const phase = position.timeS >= position.endS ? 'ended' : 'live';
    // The pages only draw again when there is another picture.
    if (index !== shown || live.phase !== phase || live.run !== open.run) {
      shown = index;
      live = { phase, run: open.run, update: open.updates[index], history: historyAt(open.points, index), message: null };
    }
  }
  for (const listener of listeners) listener();
}

async function openRun(runId: string) {
  if (runId === wanted) return;
  wanted = runId;
  const run = runs.find((r) => r.run_id === runId)!;
  try {
    const updates = await fetchUpdates(runId);
    if (wanted !== runId) return;                       // another one was chosen meanwhile
    // Another controller with the same cars: stay at the same moment. Another scenario starts like the first.
    const same = open === null || open.run.scenario_id === run.scenario_id;
    open = { run, updates, points: queuePoints(updates) };
    publish({ ...position, endS: run.duration_s, timeS: same ? position.timeS : START_S, playing: same ? position.playing : true });
  } catch (error) {
    if (wanted !== runId) return;
    wanted = null;                                      // choosing it again tries again
    open = null;
    shown = -1;
    live = { ...NOTHING, phase: 'error', message: error instanceof Error ? error.message : String(error) };
    publish(position);
  }
}

let last = 0;
let timer: number | undefined;
function subscribe(listener: () => void) {
  listeners.add(listener);
  if (listeners.size === 1) {
    last = performance.now();
    timer = window.setInterval(() => {
      const now = performance.now();
      if (open && position.playing) publish(advance(position, now - last));
      last = now;
    }, TICK_MS);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) window.clearInterval(timer);
  };
}

export function useRun(runId: string | null): LiveState {
  useEffect(() => { if (runId) void openRun(runId); }, [runId]);
  return useSyncExternalStore(subscribe, () => live);
}

export const usePosition = () => useSyncExternalStore(subscribe, () => position);
export const player = {
  toggle: () => publish(toggle(position)),
  seek: (timeS: number) => publish(seek(position, timeS)),
  speed: (speed: number) => publish({ ...position, speed }),
};
