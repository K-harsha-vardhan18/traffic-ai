// The recordings in apps/frontend/demo, written by `python -m traffic_api.demo record`: the API's answers, compressed.
import index from '../../demo/index.json';
import type { ForecastReport, GameReplay, GameRound, SimulationRun, SimulationUpdate, TrafficKpis } from '../contracts';

export interface Recording { run: SimulationRun; mean_delay_s: number; vehicles: number; fallbacks: number }
export interface Average { mean_delay_s: number; interval_s: number }

export const recordings = index.runs as Recording[];
export const runs = recordings.map((recording) => recording.run);
/** Scenario -> controller -> average over the 20 test seeds (docs/results/step-28). */
export const testResults = index.test_results as Record<string, Record<string, Average>>;

const URLS = import.meta.glob<string>('../../demo/**/*.gz', { query: '?url', import: 'default', eager: true });

async function load<T>(file: string): Promise<T> {
  const response = await fetch(URLS[`../../demo/${file}`]).catch(() => null);
  if (!response?.ok) throw new Error('The recording could not be loaded. Are you still online?');
  const bytes = new Uint8Array(await response.arrayBuffer());
  // Some servers already unpack .gz files; then these are not the first two bytes of a gzip file.
  if (bytes[0] !== 0x1f || bytes[1] !== 0x8b) return JSON.parse(new TextDecoder().decode(bytes)) as T;
  const unpacked = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
  return await new Response(unpacked).json() as T;
}

/** Keeps the last `size` files; one that failed is fetched again next time. */
function remember<T>(size: number) {
  const kept = new Map<string, Promise<T>>();
  return (file: string): Promise<T> => {
    const found = kept.get(file) ?? load<T>(file);
    kept.delete(file);
    kept.set(file, found);
    found.catch(() => kept.delete(file));
    if (kept.size > size) kept.delete(kept.keys().next().value!);
    return found;
  };
}

const updates = remember<SimulationUpdate[]>(2);          // an unpacked hour is large, so not all of them
const kpis = remember<TrafficKpis>(9);
const forecasts = remember<ForecastReport>(2);
const round = remember<{ round: GameRound; replay: GameReplay }>(1);

const folder = (runId: string) => {
  const run = runs.find((r) => r.run_id === runId);
  if (!run) throw new Error('This run is not part of the demo.');
  return `${run.scenario_id}-${run.controller_type}`;
};

export const fetchUpdates = async (runId: string) => updates(`${folder(runId)}/updates.json.gz`);
export const fetchKpis = async (runId: string) => kpis(`${folder(runId)}/kpis.json.gz`);
export const fetchForecasts = async (runId: string, horizonS: number): Promise<ForecastReport> => {
  const report = await forecasts(`${folder(runId)}/forecasts.json.gz`);
  return { ...report, horizons: report.horizons.filter((h) => h.horizon_s === horizonS) };      // as the API does
};
export const fetchRound = () => round('round.json.gz');
