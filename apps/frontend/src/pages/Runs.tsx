import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { ApiError, createRun, fetchCatalog, listRuns, sendCommand, type RunList } from '../api';
import type { ScenarioCatalog } from '../contracts';
import { Card, StatusBadge, formatClock } from '../components/ui';

const field = 'w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950';
const label = 'mb-1 block text-xs font-medium text-slate-600 dark:text-slate-300';

function NewRunForm({ catalog }: { catalog: ScenarioCatalog }) {
  const navigate = useNavigate();
  const [scenarioId, setScenarioId] = useState(catalog.scenarios.find((s) => s.scenario_id === 'medium')?.scenario_id
    ?? catalog.scenarios[0]?.scenario_id ?? '');
  const scenario = catalog.scenarios.find((s) => s.scenario_id === scenarioId);
  const [controller, setController] = useState(scenario?.controller_type ?? catalog.controllers[0]?.controller_type ?? '');
  const [seed, setSeed] = useState(String(scenario?.seed ?? 42));
  const [duration, setDuration] = useState(String(scenario?.duration_s ?? 600));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Picking a scenario resets the fields to that scenario's defaults.
  const pickScenario = (id: string) => {
    const next = catalog.scenarios.find((s) => s.scenario_id === id);
    setScenarioId(id);
    if (next) { setController(next.controller_type); setSeed(String(next.seed)); setDuration(String(next.duration_s)); }
  };

  const seedValue = Number(seed);
  const durationValue = Number(duration);
  const valid = Boolean(scenario) && Number.isInteger(seedValue) && seedValue >= 0
    && Number.isFinite(durationValue) && durationValue > 0 && Boolean(controller);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!scenario || !valid) return;
    setBusy(true);
    setError(null);
    try {
      const run = await createRun({ scenario_id: scenario.scenario_id, controller_type: controller, seed: seedValue,
                                    duration_s: durationValue, step_length_s: scenario.step_length_s });
      const started = await sendCommand(run.run_id, 'start');
      if (started.status === 'failed') throw new ApiError('The run failed to start; see the API log.', 0);
      navigate(`/?run=${run.run_id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <div className="sm:col-span-2">
        <label htmlFor="scenario" className={label}>Scenario</label>
        <select id="scenario" className={field} value={scenarioId} onChange={(e) => pickScenario(e.target.value)}>
          {catalog.scenarios.map((s) => <option key={s.scenario_id} value={s.scenario_id}>{s.scenario_id}</option>)}
        </select>
        {scenario && (
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            {scenario.description} · {scenario.network_id}, {scenario.intersections} intersections ·
            {' '}{scenario.demand_vph_per_entry} veh/h per entry
          </p>
        )}
      </div>
      <div className="sm:col-span-2">
        <label htmlFor="controller" className={label}>Controller</label>
        <select id="controller" className={field} value={controller} onChange={(e) => setController(e.target.value)}>
          {catalog.controllers.map((c) => <option key={c.controller_type} value={c.controller_type}>{c.controller_type}</option>)}
        </select>
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          {catalog.controllers.find((c) => c.controller_type === controller)?.description}
          {catalog.controllers.length === 1 && ' More controllers arrive with the optimization steps.'}
        </p>
      </div>
      <div>
        <label htmlFor="seed" className={label}>Seed</label>
        <input id="seed" className={field} inputMode="numeric" value={seed} onChange={(e) => setSeed(e.target.value)} />
      </div>
      <div>
        <label htmlFor="duration" className={label}>Duration (simulated seconds)</label>
        <input id="duration" className={field} inputMode="numeric" value={duration} onChange={(e) => setDuration(e.target.value)} />
      </div>
      <div className="flex items-end sm:col-span-2">
        <button type="submit" disabled={!valid || busy}
                className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40 dark:bg-slate-100 dark:text-slate-900">
          {busy ? 'Starting…' : 'Start and watch'}
        </button>
      </div>
      {error && <p role="alert" className="text-sm text-rose-700 sm:col-span-2 lg:col-span-4 dark:text-rose-400">{error}</p>}
    </form>
  );
}

function RunTable({ list, onWatch }: { list: RunList; onWatch: (runId: string) => void }) {
  if (list.runs.length === 0) return <p className="text-sm text-slate-500 dark:text-slate-400">No runs yet.</p>;
  return (
    // relative: keeps the visually hidden header label inside this scroll box, not the page.
    <div className="relative overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
          <tr>
            <th className="py-2 pr-4 font-medium">Run</th>
            <th className="py-2 pr-4 font-medium">Scenario</th>
            <th className="py-2 pr-4 font-medium">Controller</th>
            <th className="py-2 pr-4 text-right font-medium">Seed</th>
            <th className="py-2 pr-4 text-right font-medium">Duration</th>
            <th className="py-2 pr-4 font-medium">Status</th>
            <th className="py-2 font-medium"><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {list.runs.map((run) => (
            <tr key={run.run_id}>
              <td className="py-2 pr-4 font-mono text-xs" title={run.run_id}>{run.run_id.slice(0, 8)}</td>
              <td className="py-2 pr-4">{run.scenario_id}</td>
              <td className="py-2 pr-4">{run.controller_type}</td>
              <td className="py-2 pr-4 text-right tabular-nums">{run.seed}</td>
              <td className="py-2 pr-4 text-right tabular-nums">{formatClock(run.duration_s)}</td>
              <td className="py-2 pr-4"><StatusBadge status={run.status} /></td>
              <td className="space-x-2 py-2 text-right whitespace-nowrap">
                {run.status !== 'created' && (
                  <Link to={{ pathname: '/analytics', search: `?run=${run.run_id}` }}
                        className="text-xs font-medium text-sky-700 underline-offset-2 hover:underline dark:text-sky-400">
                    Charts
                  </Link>
                )}
                {run.status !== 'created' && (
                  <Link to={{ pathname: '/forecasts', search: `?run=${run.run_id}` }}
                        className="text-xs font-medium text-sky-700 underline-offset-2 hover:underline dark:text-sky-400">
                    Forecasts
                  </Link>
                )}
                {list.live_run_ids.includes(run.run_id) && (
                  <button type="button" onClick={() => onWatch(run.run_id)}
                          className="rounded-md border border-slate-300 px-2 py-0.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
                    Watch
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Runs() {
  const navigate = useNavigate();
  const [catalog, setCatalog] = useState<ScenarioCatalog | null>(null);
  const [list, setList] = useState<RunList | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    listRuns().then(setList).catch((err: Error) => setError(err.message));
  }, []);

  useEffect(() => {
    fetchCatalog().then(setCatalog).catch((err: Error) => setError(err.message));
    refresh();
    const timer = window.setInterval(refresh, 3000);   // statuses change while runs progress
    return () => window.clearInterval(timer);
  }, [refresh]);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Runs</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">Start a simulation and watch it live, or pick a running one.</p>
      </div>
      {error && (
        <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300">
          {error}
        </p>
      )}
      <Card title="New run">
        {catalog ? <NewRunForm catalog={catalog} /> : !error && <p className="text-sm text-slate-500">Loading scenarios…</p>}
      </Card>
      <Card title="Recent runs" action={<button type="button" onClick={refresh} className="text-xs text-slate-600 underline dark:text-slate-300">Refresh</button>}>
        {list ? <RunTable list={list} onWatch={(id) => navigate(`/?run=${id}`)} /> : !error && <p className="text-sm text-slate-500">Loading runs…</p>}
      </Card>
    </div>
  );
}
