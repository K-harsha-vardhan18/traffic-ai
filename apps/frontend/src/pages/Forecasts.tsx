import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router';
import { fetchForecasts } from '../api';
import { ForecastChart, ForecastLegend, niceMax } from '../components/ForecastChart';
import { approachLabel } from '../components/traffic';
import { Card, KpiTile, formatClock } from '../components/ui';
import type { ForecastReport } from '../contracts';
import { HORIZONS_S, approachForecasts, forecastIntersectionIds, forecastScores, pickHorizon, trafficNote } from '../data/forecasts';
import { pickIntersection } from '../data/kpis';
import { useDashboard } from '../live/DashboardContext';
import { useRunReport } from '../live/useRunReport';

const RECENT_S = 900;

/** Recorded from a real 1200 s `varied` run (seed 42); loaded only when no run is selected. */
function useSample(needed: boolean): ForecastReport | null {
  const [sample, setSample] = useState<ForecastReport | null>(null);
  useEffect(() => {
    if (needed) void import('../data/forecast-sample.json').then((m) => setSample(m.default as ForecastReport));
  }, [needed]);
  return needed ? sample : null;
}

function Choice<T extends string | number>({ label, options, selected, onSelect }: {
  label: string; options: { value: T; text: string }[]; selected: T | null; onSelect: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-2">
      <span className="text-sm text-slate-500 dark:text-slate-400">{label}</span>
      {options.map(({ value, text }) => (
        <button key={value} type="button" aria-pressed={value === selected} onClick={() => onSelect(value)}
                className={`rounded-lg border px-3 py-1.5 text-sm font-medium transition-colors ${value === selected
                  ? 'border-slate-900 bg-slate-900 text-white dark:border-slate-100 dark:bg-slate-100 dark:text-slate-900'
                  : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800'}`}>
          {text}
        </button>
      ))}
    </div>
  );
}

const MUTED = 'text-sm text-slate-500 dark:text-slate-400';

export function Forecasts() {
  const { watchedRunId, live } = useDashboard();
  const [params, setParams] = useSearchParams();
  const [recentOnly, setRecentOnly] = useState(true);
  const horizon = pickHorizon(params.get('horizon'));
  const set = (key: string, value: string) => setParams((p) => { p.set(key, value); return p; }, { replace: true });

  const status = live.update?.status;
  const active = status === 'running' || status === 'paused';
  const load = useCallback((runId: string) => fetchForecasts(runId, horizon), [horizon]);
  const { report: fetched, loading, error } = useRunReport(watchedRunId, active, load);
  const sample = useSample(watchedRunId === null);
  const report = watchedRunId ? fetched : sample;

  // Right after choosing another horizon, the previous report stays until the new one arrives.
  const shown = report && !report.horizons.some((h) => h.horizon_s === horizon) ? report.horizons[0].horizon_s : horizon;
  const ids = useMemo(() => (report ? forecastIntersectionIds(report) : []), [report]);
  const selected = pickIntersection(ids, params.get('intersection'));
  const approaches = useMemo(
    () => (report && selected ? approachForecasts(report, shown, selected, recentOnly ? RECENT_S : null) : []),
    [report, shown, selected, recentOnly]);
  const scores = report ? forecastScores(report, shown) : null;
  const note = report ? trafficNote(report.traffic) : null;

  // One scale for all charts, so they can be compared with each other.
  const points = approaches.flatMap((a) => a.points);
  const yMax = niceMax(Math.max(0, ...points.map((p) => Math.max(p.high, p.actual ?? 0))));
  const from = Math.min(...points.map((p) => p.time_s));
  const to = Math.max(...points.map((p) => p.time_s));

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Forecasts</h1>
        <p className={MUTED}>
          Vehicles arriving at each approach: predicted {shown} s ahead, then counted
          {report && ` · up to ${formatClock(report.simulation_time_s)} simulated · model ${report.model_version}`}
          {watchedRunId ? active ? ' · live, refreshed every 5 s' : ' · recorded forecasts' : ' · sample from a recorded SUMO run'}
        </p>
      </div>

      {watchedRunId && error && (
        <p role="alert" className="first-letter:uppercase rounded-lg border border-rose-500/60 bg-rose-50 px-3 py-2 text-sm text-rose-800 dark:bg-rose-950/40 dark:text-rose-300">
          {error}
        </p>
      )}
      {watchedRunId && loading && !report && <p className={MUTED}>Loading forecasts…</p>}
      {note && (
        <p role="note" className="rounded-lg border border-amber-500/60 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
          {note}
        </p>
      )}
      {report && report.issued_at_s.length === 0 && (
        <Card><p className={`py-6 text-center ${MUTED}`}>No forecast yet. The first one comes after 60 simulated seconds.</p></Card>
      )}

      {report && selected && points.length > 0 && (
        <>
          <div className="flex flex-wrap items-center gap-x-8 gap-y-3">
            <Choice label="Intersection" options={ids.map((id) => ({ value: id, text: id }))} selected={selected}
                    onSelect={(id) => set('intersection', id)} />
            <Choice label="Ahead" options={HORIZONS_S.map((h) => ({ value: h, text: `${h} s` }))} selected={horizon}
                    onSelect={(h) => set('horizon', String(h))} />
            <Choice label="Show" options={[{ value: 'recent', text: 'Last 15 min' }, { value: 'all', text: 'Whole run' }]}
                    selected={recentOnly ? 'recent' : 'all'} onSelect={(value) => setRecentOnly(value === 'recent')} />
          </div>

          <section aria-label="Scores">
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <KpiTile label="Model error" value={scores ? scores.model_error.toFixed(2) : '–'} unit="veh"
                       hint={scores
                         ? `Of ${scores.mean_arrivals.toFixed(1)} arrivals on average · bias ${scores.bias > 0 ? '+' : ''}${scores.bias.toFixed(2)}`
                         : 'Known once a forecast can be checked'} />
              <KpiTile label="5-min average error" value={scores ? scores.average_5min_error.toFixed(2) : '–'} unit="veh"
                       hint="Simple forecast: the average of the last 5 min" />
              <KpiTile label="Last period error" value={scores ? scores.last_period_error.toFixed(2) : '–'} unit="veh"
                       hint={`Simple forecast: as many as in the last ${shown} s`} />
              <KpiTile label="Inside the range" value={scores ? scores.inside_range_percent.toFixed(0) : '–'} unit="%"
                       hint={`Aim: ${report.range_percent}% or more`} />
            </div>
            <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
              All lanes of the network, since the start of the run
              {scores && ` (${scores.forecasts.toLocaleString('en')} forecasts checked)`}. One run is an illustration, not a test of the model.
            </p>
          </section>

          <section aria-label={`Arrivals at ${selected}`}>
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">Vehicles arriving at {selected} within {shown} s</h2>
              <ForecastLegend rangePercent={report.range_percent} />
            </div>
            <div className="grid gap-4 xl:grid-cols-2">
              {approaches.map((a) => (
                <Card key={a.laneId} title={`Approach ${approachLabel(a.laneId)}`}>
                  <ForecastChart title={`${selected}, approach ${approachLabel(a.laneId)}`} points={a.points} from={from} to={to}
                                 yMax={yMax} now={report.simulation_time_s} nowLabel={active ? 'now' : 'end'} />
                </Card>
              ))}
            </div>
          </section>

          <Card title="Latest numbers">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-left text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  <tr>
                    <th className="py-1.5 pr-3 font-medium">Approach</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Next {shown} s: predicted</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Range</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Last {shown} s: predicted</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Range</th>
                    <th className="py-1.5 text-right font-medium">Real</th>
                  </tr>
                </thead>
                <tbody className="tabular-nums">
                  {approaches.map(({ laneId, latest, checked }) => (
                    <tr key={laneId} className="border-t border-slate-100 dark:border-slate-800">
                      <td className="py-1.5 pr-3" title={laneId}>{approachLabel(laneId)}</td>
                      <td className="py-1.5 pr-3 text-right">{latest ? latest.expected.toFixed(1) : '–'}</td>
                      <td className="py-1.5 pr-3 text-right">{latest ? `${latest.low.toFixed(1)} – ${latest.high.toFixed(1)}` : '–'}</td>
                      <td className="py-1.5 pr-3 text-right">{checked ? checked.expected.toFixed(1) : '–'}</td>
                      <td className="py-1.5 pr-3 text-right">{checked ? `${checked.low.toFixed(1)} – ${checked.high.toFixed(1)}` : '–'}</td>
                      <td className="py-1.5 text-right">{checked?.actual ?? '–'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}
