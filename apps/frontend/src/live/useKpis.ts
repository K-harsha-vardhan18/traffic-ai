import { useEffect, useState } from 'react';
import { fetchKpis } from '../api';
import type { TrafficKpis } from '../contracts';

export interface KpiState {
  kpis: TrafficKpis | null;
  loading: boolean;
  error: string | null;
}

export const KPI_REFRESH_MS = 5000;

/**
 * GET /v1/runs/{id}/kpis (decision 0010): fetched once, then every 5 s while `active`
 * (the run is running or paused). When it stops being active, one more fetch picks up
 * the final report. Pass null to stay idle.
 */
export function useKpis(runId: string | null, active: boolean): KpiState {
  const [state, setState] = useState<KpiState>({ kpis: null, loading: false, error: null });

  // A different run starts from scratch.
  useEffect(() => { setState({ kpis: null, loading: runId !== null, error: null }); }, [runId]);

  useEffect(() => {
    if (!runId) return;
    let disposed = false;
    const load = () => fetchKpis(runId).then(
      (kpis) => { if (!disposed) setState({ kpis, loading: false, error: null }); },
      (error: Error) => { if (!disposed) setState((s) => ({ ...s, loading: false, error: error.message })); },
    );
    void load();
    const timer = active ? window.setInterval(load, KPI_REFRESH_MS) : undefined;
    return () => { disposed = true; window.clearInterval(timer); };
  }, [runId, active]);

  return state;
}
