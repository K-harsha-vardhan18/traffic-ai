import { Link } from 'react-router';
import { Card, ComingSoon, StatusBadge, formatClock } from '../components/ui';
import { intersectionIds, placeholder } from '../data/placeholder';

export function Network() {
  // Links between junctions come from lane ids such as "J1_J2_0" (from J1 to J2).
  const links = [...new Set(placeholder.observations
    .map((o) => o.lane_id.split('_'))
    .filter(([from, to]) => /^J\d+$/.test(from) && /^J\d+$/.test(to))
    .map(([from, to]) => [from, to].sort().join(' ↔ ')))].sort();
  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Network</h1>
      <ComingSoon step="Plan step 11" title="Road network view">
        Intersections and roads will be drawn here from the generated network. For now, the
        placeholder corridor has {intersectionIds.length} signalized intersections
        ({intersectionIds.join(', ')}) connected by {links.join(', ')}.
      </ComingSoon>
    </div>
  );
}

export function Runs() {
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Runs</h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">Starting and controlling runs from the browser arrives in plan step 13.</p>
        </div>
        <button type="button" disabled
                className="cursor-not-allowed rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white opacity-40 dark:bg-slate-100 dark:text-slate-900"
                title="Arrives in plan step 13">
          New run
        </button>
      </div>
      <Card>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
              <tr>
                <th className="py-2 pr-4 font-medium">Run</th>
                <th className="py-2 pr-4 font-medium">Scenario</th>
                <th className="py-2 pr-4 text-right font-medium">Seed</th>
                <th className="py-2 pr-4 text-right font-medium">Duration</th>
                <th className="py-2 font-medium">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {placeholder.recentRuns.map((run) => (
                <tr key={run.run_id}>
                  <td className="py-2 pr-4 font-mono text-xs">{run.run_id.slice(0, 8)}</td>
                  <td className="py-2 pr-4">{run.scenario_id}</td>
                  <td className="py-2 pr-4 text-right tabular-nums">{run.seed}</td>
                  <td className="py-2 pr-4 text-right tabular-nums">{formatClock(run.duration_s)}</td>
                  <td className="py-2"><StatusBadge status={run.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}

export function Analytics() {
  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Analytics</h1>
      <ComingSoon step="Plan phase 4" title="Traffic analytics and spillback detection">
        Delay, throughput and spillback indicators per intersection will appear here once the
        analytics steps are built.
      </ComingSoon>
    </div>
  );
}

export function NotFound() {
  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">Page not found</h1>
      <Link to="/" className="text-sm text-sky-700 underline dark:text-sky-400">Back to the overview</Link>
    </div>
  );
}
