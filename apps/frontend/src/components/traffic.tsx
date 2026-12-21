import {
  congestionLevel, intersectionCongestion, levelInfo,
  type CongestionLevel, type IntersectionCongestion,
} from '../data/congestion';
import type { QueuePoint, SignalSnapshot } from '../data/placeholder';
import type { LaneView } from '../data/view';
import { Card } from './ui';

// SUMO signal state characters: G/g green (priority / yielding), y yellow, r red.
function signalColour(char: string): string {
  if (char === 'G' || char === 'g') return 'var(--signal-green)';
  if (char === 'y' || char === 'Y') return 'var(--signal-yellow)';
  return 'var(--signal-red)';
}

function describeSignal(state: string): string {
  const green = [...state].filter((c) => c === 'G' || c === 'g').length;
  const yellow = [...state].filter((c) => c === 'y' || c === 'Y').length;
  return `${green} green, ${yellow} yellow, ${state.length - green - yellow} red of ${state.length} links`;
}

export function SignalHeads({ state }: { state: string }) {
  return (
    <div className="flex flex-wrap gap-1" role="img" aria-label={describeSignal(state)}>
      {[...state].map((char, index) => (
        <span
          key={index}
          className="size-3 rounded-sm ring-1 ring-black/10"
          style={{ backgroundColor: signalColour(char) }}
          title={`link ${index}: ${char}`}
        />
      ))}
    </div>
  );
}

/** "W_J1_0" -> "W", "J2_J1_0" -> "from J2": the approach a lane comes from. */
export function approachLabel(laneId: string): string {
  const from = laneId.split('_')[0];
  const lane = Number(laneId.slice(laneId.lastIndexOf('_') + 1));
  const road = /^J\d+$/.test(from) ? `from ${from}` : from;
  // Roads with several lanes (the grid's left-turn lanes, decision 0024): name every lane after the first.
  return lane > 0 ? `${road} · lane ${lane + 1}` : road;
}

/** Green / yellow / red pill for an intersection's congestion level (decision 0011). */
export function CongestionBadge({ congestion }: { congestion: IntersectionCongestion }) {
  const info = levelInfo(congestion.level);
  return (
    <span data-congestion={congestion.level}
          className="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-semibold text-white"
          style={{ backgroundColor: info.colour }}
          title={`Longest queue ${congestion.worstQueue} veh on ${congestion.worstLaneId} (${info.label}: ${info.range} veh)`}>
      {congestion.level === 'congested' && <span className="size-1.5 rounded-full bg-white motion-safe:animate-pulse" aria-hidden />}
      {info.label}
    </span>
  );
}

const CARD_ACCENT: Record<CongestionLevel, string> = {
  free: '',
  // "!" so these win over Card's default border colour.
  busy: 'border-amber-400! dark:border-amber-500!',
  congested: 'border-red-600! ring-2 ring-red-600/30 dark:border-red-500!',
};

export function IntersectionCard({ id, signal, lanes }: {
  id: string; signal: SignalSnapshot | undefined; lanes: LaneView[];
}) {
  const [congestion] = intersectionCongestion(lanes);
  const maxQueue = Math.max(1, ...lanes.map((lane) => lane.queue_length_vehicles));
  return (
    <Card title={`Intersection ${id}`} className={congestion ? CARD_ACCENT[congestion.level] : ''}
          action={congestion && (
            <span className="flex items-center gap-2">
              <span className="whitespace-nowrap text-xs tabular-nums text-slate-500 dark:text-slate-400">queue {congestion.totalQueue} veh</span>
              <CongestionBadge congestion={congestion} />
            </span>
          )}>
      {signal && (
        <div className="mb-4 space-y-1.5">
          <SignalHeads state={signal.state} />
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Phase {signal.phase} · {signal.time_in_phase_s} s in phase · {signal.remaining_s} s left
          </p>
        </div>
      )}
      <ul className="space-y-2">
        {lanes.map((lane) => (
          <li key={lane.lane_id} className="grid grid-cols-[5rem_1fr_2rem] items-center gap-2 text-xs">
            <span className="truncate text-slate-600 dark:text-slate-300" title={lane.lane_id}>
              {approachLabel(lane.lane_id)}
            </span>
            <span className="h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
              <span
                className="block h-full rounded-full"
                style={{
                  width: `${(lane.queue_length_vehicles / maxQueue) * 100}%`,
                  backgroundColor: levelInfo(congestionLevel(lane.queue_length_vehicles)).colour,
                }}
              />
            </span>
            <span className="text-right tabular-nums">{lane.queue_length_vehicles}</span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

const SERIES_COLOURS = ['#0284c7', '#7c3aed', '#db2777', '#0d9488'];

export function QueueChart({ points, series }: { points: QueuePoint[]; series: string[] }) {
  const width = 640;
  const height = 200;
  const pad = { top: 10, right: 12, bottom: 24, left: 32 };
  const t0 = points[0]?.simulation_time_s ?? 0;
  const t1 = points[points.length - 1]?.simulation_time_s ?? 1;
  const yMax = Math.max(1, ...points.flatMap((p) => series.map((id) => p[id] ?? 0)));
  const x = (t: number) => pad.left + ((t - t0) / Math.max(1, t1 - t0)) * (width - pad.left - pad.right);
  const y = (v: number) => height - pad.bottom - (v / yMax) * (height - pad.top - pad.bottom);
  // Distinct ticks only: with a maximum of 1 the midpoint rounds to 1 too (duplicate React keys).
  const yTicks = [...new Set([0, Math.round(yMax / 2), yMax])];
  const xTicks = [...new Set([t0, Math.round((t0 + t1) / 2), t1])];

  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} className="h-auto w-full" role="img"
           aria-label={`Total queue per intersection from t=${t0} s to t=${t1} s`}>
        {yTicks.map((tick) => (
          <g key={tick}>
            <line x1={pad.left} x2={width - pad.right} y1={y(tick)} y2={y(tick)}
                  className="stroke-slate-200 dark:stroke-slate-800" />
            <text x={pad.left - 6} y={y(tick)} textAnchor="end" dominantBaseline="middle"
                  className="fill-slate-500 text-[10px]">{tick}</text>
          </g>
        ))}
        {xTicks.map((t) => (
          <text key={t} x={x(t)} y={height - 6} textAnchor="middle" className="fill-slate-500 text-[10px]">
            {Math.round(t)} s
          </text>
        ))}
        {series.map((id, index) => (
          <polyline key={id} fill="none" strokeWidth={2} strokeLinejoin="round" stroke={SERIES_COLOURS[index % SERIES_COLOURS.length]}
                    points={points.map((p) => `${x(p.simulation_time_s)},${y(p[id] ?? 0)}`).join(' ')} />
        ))}
      </svg>
      <ul className="mt-2 flex flex-wrap gap-4 text-xs text-slate-600 dark:text-slate-300">
        {series.map((id, index) => (
          <li key={id} className="flex items-center gap-1.5">
            <span className="h-0.5 w-4 rounded" style={{ backgroundColor: SERIES_COLOURS[index % SERIES_COLOURS.length] }} />
            {id}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function LaneTable({ lanes }: { lanes: LaneView[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
          <tr>
            <th className="py-2 pr-4 font-medium">Lane</th>
            <th className="py-2 pr-4 font-medium">Intersection</th>
            <th className="py-2 pr-4 text-right font-medium">Vehicles</th>
            <th className="py-2 pr-4 text-right font-medium">Queue</th>
            <th className="py-2 text-right font-medium">Mean speed</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {lanes.map((o) => (
            <tr key={o.lane_id}>
              <td className="py-2 pr-4 font-mono text-xs">{o.lane_id}</td>
              <td className="py-2 pr-4">{o.intersection_id}</td>
              <td className="py-2 pr-4 text-right tabular-nums">{o.vehicle_count}</td>
              <td className="py-2 pr-4 text-right tabular-nums">{o.queue_length_vehicles}</td>
              <td className="py-2 text-right tabular-nums">{o.mean_speed_mps.toFixed(1)} m/s</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
