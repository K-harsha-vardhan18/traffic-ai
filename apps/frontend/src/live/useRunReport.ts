import { useEffect, useState } from 'react';

export interface ReportState<T> {
  report: T | null;
  loading: boolean;
  error: string | null;
}

export const REFRESH_MS = 5000;

/**
 * A report of one run: fetched once, then every 5 s while `active` (the run is running or
 * paused). When it stops being active, one more fetch picks up the final report. Pass a null
 * run to stay idle. `load` must keep its identity between renders.
 */
export function useRunReport<T>(runId: string | null, active: boolean, load: (runId: string) => Promise<T>): ReportState<T> {
  const [state, setState] = useState<ReportState<T>>({ report: null, loading: false, error: null });

  // A different run starts from scratch.
  useEffect(() => { setState({ report: null, loading: runId !== null, error: null }); }, [runId]);

  useEffect(() => {
    if (!runId) return;
    let disposed = false;
    const refresh = () => load(runId).then(
      (report) => { if (!disposed) setState({ report, loading: false, error: null }); },
      (error: Error) => { if (!disposed) setState((s) => ({ ...s, loading: false, error: error.message })); },
    );
    void refresh();
    const timer = active ? window.setInterval(refresh, REFRESH_MS) : undefined;
    return () => { disposed = true; window.clearInterval(timer); };
  }, [runId, active, load]);

  return state;
}
