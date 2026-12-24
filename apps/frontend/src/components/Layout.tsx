import { useState, type FormEvent } from 'react';
import { NavLink, Outlet, ScrollRestoration, useLocation } from 'react-router';
import { demo } from '#demo/data';
import { demoPages } from '#demo/pages';
import { sendCommand } from '../api';
import type { CommandAction } from '../contracts';
import { DashboardProvider, useDashboard } from '../live/DashboardContext';
import { StatusBadge, SyntheticBadge, formatClock } from './ui';

const NAV = [
  { to: '/', label: 'Overview', end: true },
  { to: '/network', label: 'Network' },
  { to: '/runs', label: 'Runs' },
  { to: '/analytics', label: 'Analytics' },
  { to: '/forecasts', label: 'Forecasts' },
  { to: '/play', label: 'Beat the AI' },
];

// Pages that show a finished run from its files.
const RECORDED: Record<string, string> = {
  '/analytics': 'Charts below come from the run’s recorded KPIs.',
  '/forecasts': 'Charts below come from the run’s recorded forecasts.',
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const linkClass = ({ isActive }: { isActive: boolean }) =>
  `whitespace-nowrap rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
    isActive
      ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
      : 'text-slate-600 hover:bg-slate-200 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white'
  }`;

export function Layout() {
  return (
    <DashboardProvider>
      <Shell />
      {/* New pages start at the top; back/forward restore the previous position. */}
      <ScrollRestoration />
    </DashboardProvider>
  );
}

function LiveBadge() {
  const { live } = useDashboard();
  const style = {
    connecting: 'border-sky-500/60 bg-sky-50 text-sky-800 dark:bg-sky-950/40 dark:text-sky-300',
    live: 'border-emerald-500/60 bg-emerald-50 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300',
    ended: 'border-slate-400/60 bg-slate-50 text-slate-700 dark:bg-slate-800 dark:text-slate-300',
    error: 'border-rose-500/60 bg-rose-50 text-rose-800 dark:bg-rose-950/40 dark:text-rose-300',
    idle: '',
  }[live.phase];
  const label = { connecting: 'Connecting…', live: 'Live', ended: 'Run ended', error: 'Not live', idle: '' }[live.phase];
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium ${style}`}
          title={live.message ?? undefined}>
      {live.phase === 'live' && <span className="size-1.5 animate-pulse rounded-full bg-current" aria-hidden />}
      {label}
    </span>
  );
}

function RunControls() {
  const { view, live, watchedRunId } = useDashboard();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!watchedRunId || view.source !== 'live' || live.phase !== 'live') return null;
  if (view.status !== 'running' && view.status !== 'paused') return null;

  const act = async (action: CommandAction) => {
    setBusy(true);
    setError(null);
    try {
      await sendCommand(watchedRunId, action);   // the live stream reports the new status
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  const button = 'rounded-md border px-2.5 py-1 text-xs font-medium disabled:opacity-40';
  return (
    <div className="flex items-center gap-2">
      {view.status === 'running' ? (
        <button type="button" disabled={busy} onClick={() => act('pause')}
                className={`${button} border-amber-500/60 text-amber-800 hover:bg-amber-50 dark:text-amber-300 dark:hover:bg-amber-950/40`}>
          Pause
        </button>
      ) : (
        <button type="button" disabled={busy} onClick={() => act('resume')}
                className={`${button} border-emerald-500/60 text-emerald-800 hover:bg-emerald-50 dark:text-emerald-300 dark:hover:bg-emerald-950/40`}>
          Resume
        </button>
      )}
      <button type="button" disabled={busy} onClick={() => act('stop')}
              className={`${button} border-rose-500/60 text-rose-800 hover:bg-rose-50 dark:text-rose-300 dark:hover:bg-rose-950/40`}>
        Stop
      </button>
      {error && <span role="alert" className="max-w-xs text-xs text-rose-700 dark:text-rose-400">{error}</span>}
    </div>
  );
}

function WatchForm() {
  const { watch } = useDashboard();
  const [value, setValue] = useState('');
  const valid = UUID.test(value.trim());
  const submit = (event: FormEvent) => { event.preventDefault(); if (valid) watch(value); };
  return (
    <form onSubmit={submit} className="flex items-center gap-2">
      <label htmlFor="watch-run" className="sr-only">Run id to watch live</label>
      <input id="watch-run" value={value} onChange={(e) => setValue(e.target.value)} placeholder="Run id to watch live"
             spellCheck={false} autoComplete="off"
             className="w-56 rounded-md border border-slate-300 bg-white px-2 py-1 font-mono text-xs dark:border-slate-700 dark:bg-slate-950" />
      <button type="submit" disabled={!valid}
              className="rounded-md bg-slate-900 px-2.5 py-1 text-xs font-medium text-white disabled:opacity-40 dark:bg-slate-100 dark:text-slate-900">
        Watch
      </button>
    </form>
  );
}

function Shell() {
  const { view, live, watchedRunId, stopWatching } = useDashboard();
  const location = useLocation();
  const isLive = view.source === 'live';
  // The game is not about a run, so the header with the watched run would only confuse.
  const isGame = location.pathname === '/play';
  // The demo never shows placeholder data: these pages wait for the recording.
  const waiting = demo !== null && live.update === null && ['/', '/network'].includes(location.pathname);
  return (
    <div className="min-h-screen md:grid md:grid-cols-[14rem_1fr]">
      <aside className="border-b border-slate-200 bg-white px-4 py-3 md:sticky md:top-0 md:h-screen md:border-r md:border-b-0 md:py-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center gap-2 md:mb-6">
          <span className="grid size-8 place-items-center rounded-lg bg-slate-900 text-xs font-bold text-white dark:bg-slate-100 dark:text-slate-900" aria-hidden>
            TA
          </span>
          <div>
            <p className="text-sm font-semibold leading-tight">Traffic AI</p>
            <p className="text-xs text-slate-500 dark:text-slate-400">{demo ? 'Online demo' : 'Control center'}</p>
          </div>
        </div>
        <nav aria-label="Main" className="mt-3 flex gap-1 overflow-x-auto md:mt-0 md:flex-col">
          {NAV.map((item) => (
            // Keep ?run=… so the watched run follows you between pages.
            <NavLink key={item.to} to={{ pathname: item.to, search: location.search }} end={item.end} className={linkClass}>
              {item.label}
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="min-w-0">
        {demoPages && !isGame && <demoPages.Header />}
        {!demo && !isGame && <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white/80 px-4 py-3 backdrop-blur md:px-6 dark:border-slate-800 dark:bg-slate-900/80">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium">Run</span>
            <code className="rounded bg-slate-100 px-1.5 py-0.5 text-xs dark:bg-slate-800">{(watchedRunId ?? view.runId).slice(0, 8)}</code>
            {view.scenarioId && (isLive || !watchedRunId) && (
              <span className="text-slate-500 dark:text-slate-400">{view.scenarioId}{view.seed !== null && ` · seed ${view.seed}`}</span>
            )}
            {(isLive || !watchedRunId) && <StatusBadge status={view.status} />}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {(isLive || !watchedRunId) && (
              <span className="text-sm tabular-nums text-slate-600 dark:text-slate-300">
                t = {formatClock(view.simulationTimeS)}{view.durationS !== null && ` / ${formatClock(view.durationS)}`}
              </span>
            )}
            {watchedRunId ? (
              <>
                <RunControls />
                <LiveBadge />
                <button type="button" onClick={stopWatching}
                        className="text-xs text-slate-600 underline hover:text-slate-900 dark:text-slate-300 dark:hover:text-white">
                  Stop watching
                </button>
              </>
            ) : (
              <>
                <SyntheticBadge />
                <WatchForm />
              </>
            )}
          </div>
        </header>}
        {!demo && !isGame && watchedRunId && live.phase === 'error' && (
          <div role="alert" className="border-b border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-800 md:px-6 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300">
            {live.message}{live.message && !/[.!?]$/.test(live.message) ? '. ' : ' '}
            {!isLive && (RECORDED[location.pathname] ?? 'Showing synthetic placeholder data instead.')}
          </div>
        )}
        {!demo && !isGame && watchedRunId && live.phase === 'connecting' && (
          <p className="border-b border-slate-200 px-4 py-2 text-sm text-slate-600 md:px-6 dark:border-slate-800 dark:text-slate-300">
            Waiting for the first live update… (synthetic placeholder data until then)
          </p>
        )}
        <main className="px-4 py-6 md:px-6">
          {waiting
            ? <p role={live.phase === 'error' ? 'alert' : undefined} className="text-sm">{live.message ?? 'Loading the recording…'}</p>
            : <Outlet />}
        </main>
      </div>
    </div>
  );
}
