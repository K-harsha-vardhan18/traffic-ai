import { useLocation } from 'react-router';
import { formatClock } from '../components/ui';
import { SPEEDS } from '../data/player';
import { useDashboard } from '../live/DashboardContext';
import { runs } from './files';
import { player, usePosition } from './store';
import { CONTROLLERS, REPOSITORY, SCENARIOS } from './words';

const field = 'rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950';

/** Which recording, and the player: takes the place of the live run controls. */
export function Header() {
  const { watchedRunId, watch, live } = useDashboard();
  const position = usePosition();
  const { pathname } = useLocation();
  const moving = pathname === '/' || pathname === '/network';     // the other pages show the whole hour
  const run = runs.find((r) => r.run_id === watchedRunId) ?? runs[0];
  const same = runs.filter((r) => r.scenario_id === run.scenario_id);
  // Until a newly chosen recording has loaded, the page still shows the one before it.
  const ready = live.update !== null && live.run?.run_id === run.run_id;
  const openScenario = (scenario: string) => {
    const own = runs.filter((r) => r.scenario_id === scenario);
    watch((own.find((r) => r.controller_type === run.controller_type) ?? own[0]).run_id);
  };
  return (
    <header className="border-b border-slate-200 bg-white px-4 py-3 md:px-6 dark:border-slate-800 dark:bg-slate-900">
      {pathname !== '/runs' && <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-2">
        <label className="flex items-center gap-2 text-sm">
          <span className="sr-only sm:not-sr-only">Scenario</span>
          <select aria-label="Scenario" className={field} value={run.scenario_id} onChange={(e) => openScenario(e.target.value)}>
            {Object.entries(SCENARIOS).map(([id, { title }]) => <option key={id} value={id}>{title}</option>)}
          </select>
        </label>
        <div role="group" aria-label="Signals controlled by" className="flex flex-wrap gap-1">
          {same.map((r) => (
            <button key={r.run_id} type="button" aria-pressed={r === run} onClick={() => watch(r.run_id)}
                    className={`rounded-md border px-2.5 py-1.5 text-sm font-medium ${r === run
                      ? 'border-slate-900 bg-slate-900 text-white dark:border-slate-100 dark:bg-slate-100 dark:text-slate-900'
                      : 'border-slate-300 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800'}`}>
              {CONTROLLERS[r.controller_type]}
            </button>
          ))}
        </div>
      </div>}
      {moving && <div className="mb-2 flex items-center gap-3">
        <button type="button" disabled={!ready} onClick={player.toggle}
                className="w-16 shrink-0 rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40 dark:bg-slate-100 dark:text-slate-900">
          {position.playing ? 'Pause' : 'Play'}
        </button>
        <input type="range" min={0} max={run.duration_s} step={2} value={position.timeS} disabled={!ready} aria-label="Simulated time"
               aria-valuetext={formatClock(position.timeS)} onChange={(e) => player.seek(Number(e.target.value))} className="min-w-0 flex-1" />
        <span className="text-sm tabular-nums">
          {ready ? <>{formatClock(position.timeS)}<span className="hidden sm:inline"> / {formatClock(run.duration_s)}</span></> : live.phase === 'error' ? 'Not loaded' : 'Loading…'}
        </span>
        <select aria-label="Speed" className={field} value={position.speed} onChange={(e) => player.speed(Number(e.target.value))}>
          {SPEEDS.map((speed) => <option key={speed} value={speed}>{speed}x</option>)}
        </select>
      </div>}
      <p className="text-xs text-slate-600 dark:text-slate-400">
        Recorded {moving ? 'simulation, replayed in your browser' : 'simulations, the whole hour'}. The controllers of a scenario get the same cars.{' '}
        <a href={REPOSITORY} target="_blank" rel="noreferrer" className="underline">Project on GitHub</a>
      </p>
    </header>
  );
}
