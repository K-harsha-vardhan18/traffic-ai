import { createContext, useContext, useMemo, type ReactNode } from 'react';
import { useSearchParams } from 'react-router';
import { demo } from '#demo/data';
import { liveView, placeholderView, type DashboardView } from '../data/view';
import { useLiveRun, type LiveState } from './useLiveRun';

interface DashboardContextValue {
  view: DashboardView;          // live data once it arrives, otherwise the synthetic placeholder
  live: LiveState;
  watchedRunId: string | null;  // ?run=<uuid> in the URL
  changing: boolean;            // the run's reports still grow: never in the demo
  watch: (runId: string) => void;
  stopWatching: () => void;
}

const DashboardContext = createContext<DashboardContextValue | null>(null);
const PLACEHOLDER = placeholderView();
const useRun = demo?.useRun ?? useLiveRun;

export function DashboardProvider({ children }: { children: ReactNode }) {
  const [params, setParams] = useSearchParams();
  const inAddress = params.get('run')?.trim() || null;
  const watchedRunId = demo ? demo.pickRunId(inAddress) : inAddress;
  const live = useRun(watchedRunId);
  const status = live.update?.status;
  const changing = !demo && (status === 'running' || status === 'paused');
  const value = useMemo<DashboardContextValue>(() => ({
    view: liveView(live) ?? PLACEHOLDER,
    live,
    watchedRunId,
    changing,
    watch: (runId) => setParams((p) => { p.set('run', runId.trim()); return p; }),
    stopWatching: () => setParams((p) => { p.delete('run'); return p; }),
  }), [live, watchedRunId, changing, setParams]);
  return <DashboardContext.Provider value={value}>{children}</DashboardContext.Provider>;
}

export function useDashboard(): DashboardContextValue {
  const value = useContext(DashboardContext);
  if (!value) throw new Error('useDashboard must be used inside DashboardProvider');
  return value;
}
