import { useMemo } from 'react';
import { useSearchParams } from 'react-router';
import { fetchKpis } from '../api';
import { KpiChart } from '../components/KpiChart';
import { approachLabel } from '../components/traffic';
import { Card, KpiTile, formatClock } from '../components/ui';
import type { TrafficKpis } from '../contracts';
import { intersectionSeries, kpiIntersectionIds, pickIntersection } from '../data/kpis';
import sample from '../data/kpis-sample.json';
import { useDashboard } from '../live/DashboardContext';
import { useRunReport } from '../live/useRunReport';

// Recorded from a real 600 s `medium` corridor run (60 s windows); shown when no run is selected.
const SAMPLE = sample as TrafficKpis;

const one = (value: number | null, digits = 1) => (value === null ? '–' : value.toFixed(digits));

export function Analytics() {
  const { watchedRunId, live } = useDashboard();
  const [params, setParams] = useSearchParams();
  const status = live.update?.status;
  const { report: fetched, loading, error } = useRunReport(watchedRunId, status === 'running' || status === 'paused', fetchKpis);
  const kpis = watchedRunId ? fetched : SAMPLE;

  const ids = useMemo(() => (kpis ? kpiIntersectionIds(kpis) : []), [kpis]);
  const selected = pickIntersection(ids, params.get('intersection'));
  const series = useMemo(() => (kpis && selected ? intersectionSeries(kpis, selected) : null), [kpis, selected]);
  const select = (id: string) => setParams((p) => { p.set('intersection', id); return p; }, { replace: true });

  const points = series?.points ?? [];
  const ends = points.map((p) => p.end_s);
  const partial = points.map((p) => p.partial);
  const latestPoint = [...points].reverse().find((p) => !p.partial) ?? points[points.length - 1];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Analytics</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Queue lengths, arrival rates and delay per intersection
          {kpis && `, one point per ${kpis.window_s} s window · up to ${formatClock(kpis.simulation_time_s)} simulated`}
          {watchedRunId
            ? status === 'running' || status === 'paused' ? ' · live, refreshed every 5 s' : ' · run KPIs'
            : ' · sample from a recorded SUMO run'}
        </p>
      </div>

      {watchedRunId && error && (
        <p role="alert" className="rounded-lg border border-rose-500/60 bg-rose-50 px-3 py-2 text-sm text-rose-800 dark:bg-rose-950/40 dark:text-rose-300">
          {error}
        </p>
      )}
      {watchedRunId && loading && !kpis && <p className="text-sm text-slate-500 dark:text-slate-400">Loading KPIs…</p>}

      {kpis && ids.length === 0 && (
        <Card><p className="py-6 text-center text-sm text-slate-500 dark:text-slate-400">No KPI windows yet. Charts appear after the first simulated step.</p></Card>
      )}

      {series && selected && (
        <>
          <div role="tablist" aria-label="Intersection" className="flex flex-wrap gap-2">
            {ids.map((id) => (
              <button key={id} type="button" role="tab" aria-selected={id === selected} onClick={() => select(id)}
                      className={`rounded-lg border px-3 py-1.5 text-sm font-medium transition-colors ${id === selected
                        ? 'border-slate-900 bg-slate-900 text-white dark:border-slate-100 dark:bg-slate-100 dark:text-slate-900'
                        : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800'}`}>
                {id}
              </button>
            ))}
          </div>

          {latestPoint && (
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <KpiTile label={`${selected} mean queue`} value={one(latestPoint.meanQueue)} unit="veh"
                       hint={`max ${latestPoint.maxQueue} · window ${latestPoint.start_s}–${latestPoint.end_s} s`} />
              <KpiTile label="Arrival rate" value={latestPoint.arrivalRate.toFixed(0)} unit="veh/h" />
              <KpiTile label="Throughput" value={latestPoint.throughput.toFixed(0)} unit="veh/h" />
              <KpiTile label="Mean delay" value={one(latestPoint.meanDelay)}
                       unit={latestPoint.meanDelay === null ? undefined : 's/veh'} hint="Halted time per vehicle that cleared" />
            </div>
          )}

          <div className="grid gap-4 xl:grid-cols-2">
            <Card title={`Queue length at ${selected}`}>
              <KpiChart title={`Queue length at ${selected}`} unit="veh" ends={ends} partial={partial} series={[
                { label: 'Mean queue', colour: '#0284c7', values: points.map((p) => p.meanQueue) },
                { label: 'Max queue', colour: '#7c3aed', values: points.map((p) => p.maxQueue), dashed: true },
              ]} />
            </Card>
            <Card title={`Arrivals vs throughput at ${selected}`}>
              <KpiChart title={`Arrivals vs throughput at ${selected}`} unit="veh/h" ends={ends} partial={partial} series={[
                { label: 'Arrival rate', colour: '#db2777', values: points.map((p) => p.arrivalRate) },
                { label: 'Throughput', colour: '#0d9488', values: points.map((p) => p.throughput) },
              ]} />
            </Card>
            <Card title={`Mean delay at ${selected}`}>
              <KpiChart title={`Mean delay at ${selected}`} unit="s/veh" ends={ends} partial={partial} series={[
                { label: 'Mean delay', colour: '#ea580c', values: points.map((p) => p.meanDelay) },
              ]} />
            </Card>
            <Card title={series.latest ? `Approaches, window ${series.latest.start_s}–${series.latest.end_s} s${series.latest.partial ? ' (partial)' : ''}` : 'Approaches'}>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    <tr>
                      <th className="py-1.5 pr-3 font-medium">Approach</th>
                      <th className="py-1.5 pr-3 text-right font-medium">Arrivals veh/h</th>
                      <th className="py-1.5 pr-3 text-right font-medium">Departures veh/h</th>
                      <th className="py-1.5 pr-3 text-right font-medium">Queue mean / max</th>
                      <th className="py-1.5 text-right font-medium">Delay s/veh</th>
                    </tr>
                  </thead>
                  <tbody className="tabular-nums">
                    {series.latest?.approaches.map((a) => (
                      <tr key={a.approach_id} className="border-t border-slate-100 dark:border-slate-800">
                        <td className="py-1.5 pr-3" title={a.approach_id}>{approachLabel(`${a.approach_id}_0`)}</td>
                        <td className="py-1.5 pr-3 text-right">{a.arrival_rate_vph.toFixed(0)}</td>
                        <td className="py-1.5 pr-3 text-right">{a.departure_rate_vph.toFixed(0)}</td>
                        <td className="py-1.5 pr-3 text-right">{a.mean_queue_vehicles.toFixed(1)} / {a.max_queue_vehicles}</td>
                        <td className="py-1.5 text-right">{one(a.mean_delay_s)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
                Hollow points are partial windows. Delay is undefined (–) in a window where no vehicle cleared.
                Definitions: decision 0009.
              </p>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
