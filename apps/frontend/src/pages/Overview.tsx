import { IntersectionCard, LaneTable, QueueChart } from '../components/traffic';
import { Card, KpiTile, formatClock } from '../components/ui';
import { intersectionIds, placeholder } from '../data/placeholder';

export function Overview() {
  const { observations, signals, summary, queueHistory, run } = placeholder;
  const queues = observations.map((o) => o.queue_length_vehicles);
  const meanQueue = queues.reduce((a, b) => a + b, 0) / Math.max(1, queues.length);
  const vehiclesNow = observations.reduce((sum, o) => sum + o.vehicle_count, 0);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Overview</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          {intersectionIds.length}-intersection corridor · simulated time {formatClock(summary.simulation_time_s)} of {formatClock(run.duration_s)}
        </p>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <KpiTile label="Vehicles on lanes" value={String(vehiclesNow)} hint={`${summary.departed_vehicles} departed so far`} />
        <KpiTile label="Completed trips" value={String(summary.completed_vehicles)} />
        <KpiTile label="Mean queue / lane" value={meanQueue.toFixed(1)} unit="veh" />
        <KpiTile label="Avg wait (completed)" value={summary.average_completed_waiting_time_s.toFixed(1)} unit="s" />
        <KpiTile label="Teleports / collisions" value={`${summary.teleports_started} / ${summary.colliding_vehicles}`}
                 hint="Tracked in every run" />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        {intersectionIds.map((id) => (
          <IntersectionCard key={id} id={id} signal={signals.find((s) => s.intersection_id === id)}
                            lanes={observations.filter((o) => o.intersection_id === id)} />
        ))}
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Total queue per intersection (vehicles)">
          <QueueChart points={queueHistory} series={intersectionIds} />
        </Card>
        <Card title="Lanes">
          <LaneTable observations={observations} />
        </Card>
      </div>
    </div>
  );
}
