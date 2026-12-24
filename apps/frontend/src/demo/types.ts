import type { ComponentType } from 'react';
import type { ForecastReport, TrafficKpis } from '../contracts';
import type { LiveState } from '../live/useLiveRun';

/** What replaces the API in the browser demo (decision 0028). */
export interface DemoData {
  pickRunId: (wanted: string | null) => string;
  useRun: (runId: string | null) => LiveState;
  fetchKpis: (runId: string) => Promise<TrafficKpis>;
  fetchForecasts: (runId: string, horizonS: number) => Promise<ForecastReport>;
}

/** What the demo shows instead of the live run controls, the new-run form and the playable game. */
export interface DemoPages {
  Header: ComponentType;
  Runs: ComponentType;
  Play: ComponentType;
}
