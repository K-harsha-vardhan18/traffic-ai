// The browser demo: recorded files instead of the API (plan step 29, decision 0028).
// Must not import the pages: they use the dashboard, and the dashboard uses this file.
import { pickRun } from '../data/player';
import { fetchForecasts, fetchKpis, runs } from './files';
import { useRun } from './store';
import type { DemoData } from './types';

export const demo: DemoData | null = {
  pickRunId: (wanted) => pickRun(runs, wanted).run_id,
  useRun, fetchKpis, fetchForecasts,
};
