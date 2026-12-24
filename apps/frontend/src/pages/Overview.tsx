import { demo } from '#demo/data';
import { IntersectionCard, LaneTable, QueueChart } from '../components/traffic';
import { Card, KpiTile, formatClock } from '../components/ui';
import { congestionCounts, intersectionCongestion } from '../data/congestion';
import { useDashboard } from '../live/DashboardContext';

export function Overview() {
  const { view } = useDashboard();
  const { lanes, signals, totals, queueHistory, intersectionIds } = view;
  const congestion = intersectionCongestion(lanes);
  const counts = congestionCounts(congestion);
  const congestedIds = congestion.filter((c) => c.level === 'congested').map((c) => c.intersectionId);
  const meanQueue = lanes.reduce((sum, lane) => sum + lane.queue_length_vehicles, 0) / Math.max(1, lanes.length);
  const vehiclesNow = lanes.reduce((sum, lane) => sum + lane.vehicle_count, 0);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Overview</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          {intersectionIds.length}-intersection network · simulated time {formatClock(view.simulationTimeS)}
          {view.durationS !== null && ` of ${formatClock(view.durationS)}`}
          {view.source === 'live' ? demo ? ' · recorded' : ' · live' : ' · synthetic placeholder data'}
        </p>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        <KpiTile label="Vehicles on lanes" value={String(vehiclesNow)} hint={`${totals.departed} departed so far`} />
        <KpiTile label="Completed trips" value={String(totals.completed)} />
        <KpiTile label="Mean queue / lane" value={meanQueue.toFixed(1)} unit="veh" />
        <KpiTile label="Avg wait (completed)" value={totals.avgWaitS === null ? '–' : totals.avgWaitS.toFixed(1)}
                 unit={totals.avgWaitS === null ? undefined : 's'} />
        <KpiTile label="Teleports / collisions" value={`${totals.teleports} / ${totals.collisions}`} hint="Tracked in every run" />
        <KpiTile label="Congested intersections" value={`${counts.congested} / ${congestion.length}`}
                 hint={congestedIds.length ? congestedIds.join(', ') : `${counts.busy} busy`} />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        {intersectionIds.map((id) => (
          <IntersectionCard key={id} id={id} signal={signals.find((s) => s.intersection_id === id)}
                            lanes={lanes.filter((lane) => lane.intersection_id === id)} />
        ))}
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Total queue per intersection (vehicles)">
          {queueHistory.length > 1
            ? <QueueChart points={queueHistory} series={intersectionIds} />
            : <p className="py-10 text-center text-sm text-slate-500 dark:text-slate-400">Collecting data…</p>}
        </Card>
        <Card title="Lanes">
          <LaneTable lanes={lanes} />
        </Card>
      </div>
    </div>
  );
}
