import type { NetworkLayout } from '../data/networks';
import { CONGESTION_LEVELS, congestionLevel, intersectionCongestion, levelInfo } from '../data/congestion';
import type { LaneView } from '../data/view';

// Lanes without data (outgoing lanes, or no run): muted, so measured lanes stand out.
const NO_DATA = '#64748b';

/** An edge takes the level of its worst lane, the same rule as an intersection (decision 0011). */
function queueColour(worstLaneQueue: number | undefined): string {
  if (worstLaneQueue === undefined) return NO_DATA;
  return levelInfo(congestionLevel(worstLaneQueue)).colour;
}

export function NetworkMap({ layout, observations = [], selected, onSelect }: {
  layout: NetworkLayout;
  observations?: LaneView[];
  selected?: string;
  onSelect?: (intersectionId: string) => void;
}) {
  const nodes = new Map(layout.nodes.map((node) => [node.id, node]));
  const queueByLane = new Map(observations.map((o) => [o.lane_id, o.queue_length_vehicles]));
  const signals = layout.nodes.filter((node) => node.kind === 'signal');
  const congestion = new Map(intersectionCongestion(observations).map((entry) => [entry.intersectionId, entry]));

  // Sizes scale with the junction spacing, so any grid size draws the same way.
  const spacing = Math.min(...layout.edges.map((e) => e.length_m));
  const road = spacing * 0.09;
  const radius = spacing * 0.14;
  const font = spacing * 0.11;
  const xs = layout.nodes.map((n) => n.x);
  const ys = layout.nodes.map((n) => -n.y);             // SVG y points down; SUMO y points north
  const pad = spacing * 0.35;
  const minX = Math.min(...xs) - pad;
  const minY = Math.min(...ys) - pad;
  const width = Math.max(...xs) - Math.min(...xs) + 2 * pad;
  const height = Math.max(...ys) - Math.min(...ys) + 2 * pad;

  const roads = new Map<string, [string, string]>();
  for (const edge of layout.edges) {
    const key = [edge.from, edge.to].sort().join('|');
    roads.set(key, [edge.from, edge.to]);
  }

  return (
    <svg viewBox={`${minX} ${minY} ${width} ${height}`} className="h-auto w-full select-none" role="img"
         aria-label={`Road network ${layout.network_id}: ${signals.length} signalized intersections and ${roads.size} roads`}>
      {/* Road surfaces, one per road (both directions). */}
      {[...roads.values()].map(([a, b]) => {
        const p = nodes.get(a)!; const q = nodes.get(b)!;
        return <line key={`${a}|${b}`} x1={p.x} y1={-p.y} x2={q.x} y2={-q.y}
                     strokeWidth={road} strokeLinecap="round" className="stroke-slate-300 dark:stroke-slate-700" />;
      })}

      {/* One line per directed edge, offset to the right of travel, coloured by its lanes' queue. */}
      {layout.edges.map((edge) => {
        const p = nodes.get(edge.from)!; const q = nodes.get(edge.to)!;
        const dx = q.x - p.x; const dy = -q.y + p.y; const len = Math.hypot(dx, dy) || 1;
        const ox = (-dy / len) * road * 0.25; const oy = (dx / len) * road * 0.25;  // right-hand side
        const trim = (q.kind === 'signal' ? radius * 1.25 : road * 0.3) / len;
        const queues = edge.lanes.map((lane) => queueByLane.get(lane)).filter((v): v is number => v !== undefined);
        const queue = queues.length ? queues.reduce((a, b) => a + b, 0) : undefined;
        const worstLane = queues.length ? Math.max(...queues) : undefined;
        const x1 = p.x + ox + dx * trim; const y1 = -p.y + oy + dy * trim;
        const x2 = q.x + ox - dx * trim; const y2 = -q.y + oy - dy * trim;
        return (
          <g key={edge.id}>
            <line x1={x1} y1={y1} x2={x2} y2={y2} stroke={queueColour(worstLane)} strokeWidth={road * 0.32} strokeLinecap="round">
              <title>{`${edge.id} (${edge.from} → ${edge.to}, ${edge.length_m} m)${queue === undefined ? '' : `: queue ${queue} veh`}`}</title>
            </line>
            {/* Arrow tip at the downstream end shows the direction of travel. */}
            <circle cx={x2} cy={y2} r={road * 0.22} fill={queueColour(worstLane)} />
          </g>
        );
      })}

      {layout.nodes.filter((node) => node.kind === 'boundary').map((node) => {
        // Put the label beyond the road end, pointing away from the junction it connects to.
        const edge = layout.edges.find((e) => e.from === node.id)!;
        const to = nodes.get(edge.to)!;
        const dx = node.x - to.x; const dy = -node.y + to.y; const len = Math.hypot(dx, dy) || 1;
        const gap = road * 0.5 + font * 0.6;
        return (
          <g key={node.id}>
            <rect x={node.x - road * 0.45} y={-node.y - road * 0.45} width={road * 0.9} height={road * 0.9} rx={road * 0.15}
                  className="fill-slate-400 dark:fill-slate-500" />
            <text x={node.x + (dx / len) * gap} y={-node.y + (dy / len) * gap} textAnchor="middle" dominantBaseline="central"
                  fontSize={font * 0.7} className="fill-slate-500 dark:fill-slate-400">{node.id}</text>
          </g>
        );
      })}

      {signals.map((node) => {
        const isSelected = node.id === selected;
        const state = congestion.get(node.id);
        const info = state && levelInfo(state.level);
        return (
          <g key={node.id} role={onSelect ? 'button' : undefined} tabIndex={onSelect ? 0 : undefined}
             aria-label={`Intersection ${node.id}${state && info
               ? `, ${info.label.toLowerCase()}: longest queue ${state.worstQueue} vehicles, total ${state.totalQueue}` : ''}`}
             aria-pressed={onSelect ? isSelected : undefined}
             data-congestion={state?.level}
             className={onSelect ? 'cursor-pointer focus:outline-none' : undefined}
             onClick={() => onSelect?.(node.id)}
             onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect?.(node.id); } }}>
            {state && info && <title>{`${node.id}: ${info.label} (longest queue ${state.worstQueue} veh on ${state.worstLaneId})`}</title>}
            {/* Congestion halo: busy and congested intersections stand out; congested ones pulse. */}
            {state && info && state.level !== 'free' && (
              <circle cx={node.x} cy={-node.y} r={radius * (state.level === 'congested' ? 1.75 : 1.5)} fill={info.colour}
                      fillOpacity={state.level === 'congested' ? 0.35 : 0.25}
                      className={state.level === 'congested' ? 'motion-safe:animate-pulse' : undefined} />
            )}
            {isSelected && (
              <circle cx={node.x} cy={-node.y} r={radius * 1.32} fill="none" strokeWidth={radius * 0.14}
                      className="stroke-sky-600 dark:stroke-sky-400" />
            )}
            <circle cx={node.x} cy={-node.y} r={radius} strokeWidth={radius * (info ? 0.24 : 0.16)}
                    stroke={info?.colour}
                    className={info ? 'fill-white dark:fill-slate-900' : 'fill-white stroke-slate-800 dark:fill-slate-900 dark:stroke-slate-200'} />
            <text x={node.x} y={-node.y} textAnchor="middle" dominantBaseline="central" fontSize={font} fontWeight={600}
                  className="fill-slate-900 dark:fill-slate-100">{node.id}</text>
          </g>
        );
      })}
    </svg>
  );
}

export function QueueLegend() {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600 dark:text-slate-300">
      <li className="font-medium">Longest lane queue (veh):</li>
      {CONGESTION_LEVELS.map((band) => (
        <li key={band.level} className="flex items-center gap-1.5">
          <span className="h-1.5 w-5 rounded-full" style={{ backgroundColor: band.colour }} />{band.label} {band.range}
        </li>
      ))}
      <li className="flex items-center gap-1.5">
        <span className="h-1.5 w-5 rounded-full" style={{ backgroundColor: NO_DATA }} />outgoing / no data
      </li>
    </ul>
  );
}

/** Undirected junction-to-junction connections, e.g. "J1 ↔ J2". */
export function connections(layout: NetworkLayout): string[] {
  const kind = new Map(layout.nodes.map((node) => [node.id, node.kind]));
  return [...new Set(layout.edges
    .filter((e) => kind.get(e.from) === 'signal' && kind.get(e.to) === 'signal')
    .map((e) => [e.from, e.to].sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).join(' ↔ ')))]
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
}
