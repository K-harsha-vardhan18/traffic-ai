import { useEffect, useState } from 'react';
import type { SimulationRun, SimulationUpdate } from '../contracts';
import type { QueuePoint } from '../data/placeholder';

export type LivePhase = 'idle' | 'connecting' | 'live' | 'ended' | 'error';

export interface LiveState {
  phase: LivePhase;
  run: SimulationRun | null;       // from GET /v1/runs/{id}: scenario, seed, duration
  update: SimulationUpdate | null; // latest message
  history: QueuePoint[];           // total queue per intersection over simulated time
  message: string | null;          // why the connection ended, for errors
}

const IDLE: LiveState = { phase: 'idle', run: null, update: null, history: [], message: null };
const MAX_HISTORY = 360;

export function liveUrl(runId: string, location: Location = window.location): string {
  const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${protocol}://${location.host}/v1/runs/${encodeURIComponent(runId)}/live`;
}

/** One history point per simulated time; status-only messages (same step) do not add points. */
export function appendHistory(history: QueuePoint[], update: SimulationUpdate): QueuePoint[] {
  const last = history[history.length - 1];
  if (last && last.simulation_time_s >= update.simulation_time_s) return history;
  const point: QueuePoint = { simulation_time_s: update.simulation_time_s };
  for (const lane of update.lanes) point[lane.intersection_id] = (point[lane.intersection_id] ?? 0) + lane.queue_length_vehicles;
  const next = [...history, point];
  return next.length > MAX_HISTORY ? next.slice(next.length - MAX_HISTORY) : next;
}

export function closeMessage(code: number, reason: string): string {
  if (code === 4404) return 'Run not found.';
  if (code === 4409) return reason || 'This run is not live in the API right now.';
  return reason || `Connection closed (code ${code}). Is the API running?`;
}

/** Follows a run's live WebSocket (decision 0007). Pass null to stay idle. */
export function useLiveRun(runId: string | null): LiveState {
  const [state, setState] = useState<LiveState>(IDLE);

  useEffect(() => {
    if (!runId) { setState(IDLE); return; }
    setState({ ...IDLE, phase: 'connecting' });
    let disposed = false;

    fetch(`/v1/runs/${encodeURIComponent(runId)}`)
      .then((response) => (response.ok ? response.json() : null))
      .then((run: SimulationRun | null) => { if (!disposed && run) setState((s) => ({ ...s, run })); })
      .catch(() => undefined);

    const socket = new WebSocket(liveUrl(runId));
    socket.onmessage = (event) => {
      const update = JSON.parse(event.data) as SimulationUpdate;
      setState((s) => ({ ...s, phase: 'live', update, history: appendHistory(s.history, update) }));
    };
    socket.onclose = (event) => {
      if (disposed) return;
      setState((s) => (event.code === 1000 && s.update
        ? { ...s, phase: 'ended', message: null }
        : { ...s, phase: 'error', message: closeMessage(event.code, event.reason) }));
    };
    return () => { disposed = true; socket.close(); };
  }, [runId]);

  return state;
}
