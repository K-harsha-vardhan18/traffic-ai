// Calls to the traffic API (same origin; the Vite dev server proxies /v1 to it).
import { demo } from '#demo/data';
import type { CommandAction, ForecastReport, GameAction, GameReplay, GameRound, ScenarioCatalog, SimulationRun, TrafficKpis } from './contracts';

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  if (demo) throw new ApiError('The online demo has recorded runs only.', 0);
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers: { 'Content-Type': 'application/json', ...init?.headers } });
  } catch {
    throw new ApiError('The API is not reachable. Is it running on http://127.0.0.1:8000?', 0);
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body && typeof body.detail === 'string' ? body.detail : `HTTP ${response.status}`;
    throw new ApiError(response.status === 502 || response.status === 504 ? 'The API is not reachable.' : detail, response.status);
  }
  return body as T;
}

export const fetchCatalog = () => request<ScenarioCatalog>('/v1/scenarios');

export interface RunList { runs: SimulationRun[]; live_run_ids: string[] }
export const listRuns = (limit = 20) => request<RunList>(`/v1/runs?limit=${limit}`);

export interface NewRun { scenario_id: string; controller_type: string; seed: number; duration_s: number; step_length_s: number }
export const createRun = (run: NewRun) =>
  request<SimulationRun>('/v1/runs', {
    method: 'POST',
    body: JSON.stringify({ schema_version: '1.2.0', run_id: crypto.randomUUID(), status: 'created', ...run }),
  });

export const sendCommand = (runId: string, action: CommandAction) =>
  request<SimulationRun>(`/v1/runs/${encodeURIComponent(runId)}/commands`, {
    method: 'POST',
    body: JSON.stringify({ schema_version: '1.1.0', run_id: runId, command_id: crypto.randomUUID(), action }),
  });

/** TrafficKpis for a run: live while it runs in the API, else its kpis.json (decision 0010). */
export const fetchKpis = demo?.fetchKpis
  ?? ((runId: string) => request<TrafficKpis>(`/v1/runs/${encodeURIComponent(runId)}/kpis`));

/** ForecastReport for one horizon: live, else the run's forecast_report.json (decision 0018). */
export const fetchForecasts = demo?.fetchForecasts ?? ((runId: string, horizonS: number) =>
  request<ForecastReport>(`/v1/runs/${encodeURIComponent(runId)}/forecasts?horizon_s=${horizonS}`));

// "Beat the AI" (decision 0027)
export const createRound = (roundNumber: number, speed: 1 | 2) =>
  request<GameRound>('/v1/games', {
    method: 'POST',
    body: JSON.stringify({ schema_version: '1.0.0', game_id: crypto.randomUUID(), round_number: roundNumber, speed,
      duration_s: 180, status: 'ready', forecast_model: null, result: null }),
  });
export const fetchRound = (gameId: string) => request<GameRound>(`/v1/games/${encodeURIComponent(gameId)}`);
export const fetchReplay = (gameId: string) => request<GameReplay>(`/v1/games/${encodeURIComponent(gameId)}/replay`);
/** keepalive: still sent when the page is being closed. */
export const sendGameCommand = (gameId: string, action: GameAction) =>
  request<GameRound>(`/v1/games/${encodeURIComponent(gameId)}/commands`, {
    method: 'POST', keepalive: true,
    body: JSON.stringify({ schema_version: '1.0.0', game_id: gameId, command_id: crypto.randomUUID(), action }),
  });
