import { useState } from 'react';
import { demo } from '#demo/data';
import { NetworkMap, QueueLegend, connections } from '../components/NetworkMap';
import { CongestionBadge, SignalHeads, approachLabel } from '../components/traffic';
import { Card } from '../components/ui';
import { intersectionCongestion } from '../data/congestion';
import { networks } from '../data/networks';
import { useDashboard } from '../live/DashboardContext';

type View = keyof typeof networks;

const VIEWS: { key: View; label: string }[] = [
  { key: 'corridor', label: 'Corridor (3 intersections)' },
  { key: 'grid', label: 'Grid (12 intersections)' },
];

/** The layout whose lanes include every lane in the data, if any. */
function layoutFor(laneIds: string[]): View | null {
  for (const option of VIEWS) {
    const drawn = new Set(networks[option.key].edges.flatMap((e) => e.lanes));
    if (laneIds.length > 0 && laneIds.every((id) => drawn.has(id))) return option.key;
  }
  return null;
}

export function Network() {
  const { view: data } = useDashboard();
  const dataLayout = layoutFor(data.lanes.map((lane) => lane.lane_id));
  const [chosen, setView] = useState<View | null>(null);
  const view = chosen ?? dataLayout ?? 'corridor';
  const [selected, setSelected] = useState('J1');
  const layout = networks[view];
  const hasData = view === dataLayout;                        // the data's lanes are on this map
  const observations = hasData ? data.lanes : [];
  const signalIds = layout.nodes.filter((n) => n.kind === 'signal').map((n) => n.id);
  const current = signalIds.includes(selected) ? selected : signalIds[0];
  const signal = hasData ? data.signals.find((s) => s.intersection_id === current) : undefined;
  const approaches = observations.filter((o) => o.intersection_id === current);
  const [congestion] = intersectionCongestion(approaches);
  const links = connections(layout);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Network</h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Drawn from the simulation's network generator (<code className="text-xs">{layout.network_id}</code>):
            {' '}{signalIds.length} signalized intersections, {layout.edges.length / 2} roads.
          </p>
        </div>
        <div role="tablist" aria-label="Network" className="inline-flex rounded-lg bg-slate-200 p-1 dark:bg-slate-800">
          {VIEWS.map((option) => (
            <button key={option.key} type="button" role="tab" aria-selected={view === option.key}
                    onClick={() => setView(option.key)}
                    className={`rounded-md px-3 py-1.5 text-sm font-medium ${view === option.key
                      ? 'bg-white text-slate-900 shadow-sm dark:bg-slate-950 dark:text-white'
                      : 'text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white'}`}>
              {option.label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_20rem]">
        <Card title="Road network">
          <NetworkMap layout={layout} observations={observations} selected={current} onSelect={setSelected} />
          <div className="mt-3"><QueueLegend /></div>
          <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
            Each road carries one line per direction, on the right-hand side; the dot marks the downstream end.
            {hasData ? ` Incoming lanes are coloured by queue length; each intersection takes the colour of its longest lane queue, and busy or congested ones get a halo (${data.source === 'live' ? demo ? 'recorded run' : 'live run' : 'synthetic placeholder data'}).`
                     : ' Generator preview: no run data for this network.'}
            {' '}Select an intersection for details.
          </p>
        </Card>

        <Card title={`Intersection ${current}`} action={congestion && <CongestionBadge congestion={congestion} />}>
          {signal ? (
            <div className="mb-4 space-y-1.5">
              <SignalHeads state={signal.state} />
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Phase {signal.phase} · {signal.time_in_phase_s} s in phase · {signal.remaining_s} s left
              </p>
            </div>
          ) : (
            <p className="mb-4 text-xs text-slate-500 dark:text-slate-400">No signal data for this network yet.</p>
          )}
          {approaches.length > 0 && (
            <table className="mb-4 w-full text-left text-sm">
              <thead className="text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
                <tr><th className="py-1 font-medium">Approach</th><th className="py-1 text-right font-medium">Queue</th><th className="py-1 text-right font-medium">Vehicles</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {approaches.map((o) => (
                  <tr key={o.lane_id}>
                    <td className="py-1" title={o.lane_id}>{approachLabel(o.lane_id)}</td>
                    <td className="py-1 text-right tabular-nums">{o.queue_length_vehicles}</td>
                    <td className="py-1 text-right tabular-nums">{o.vehicle_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Connected to</h3>
          <p className="mt-1 text-sm">
            {layout.edges.filter((e) => e.from === current).map((e) => e.to).join(', ')}
          </p>
        </Card>
      </div>

      <Card title="Intersection connections">
        <ul className="flex flex-wrap gap-2 text-sm">
          {links.map((link) => (
            <li key={link} className="rounded-md bg-slate-100 px-2 py-1 tabular-nums dark:bg-slate-800">{link}</li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
