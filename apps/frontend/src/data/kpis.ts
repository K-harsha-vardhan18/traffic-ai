// Chart data for one intersection from a TrafficKpis report (decision 0010).
// Type-only imports: tests/frontend-kpis.test.mjs runs this file directly with Node.
import type { KpiApproach, TrafficKpis } from '../contracts';

export interface KpiPoint {
  start_s: number;
  end_s: number;
  partial: boolean;            // the window is still filling (live run) or cut short by the run's end
  meanQueue: number;           // veh, time mean over the window
  maxQueue: number;            // veh
  arrivalRate: number;         // veh/h
  throughput: number;          // veh/h
  meanDelay: number | null;    // s/veh; null when no vehicle cleared the intersection in the window
}

export interface IntersectionSeries {
  intersectionId: string;
  points: KpiPoint[];
  /** The newest complete window (or the only, partial, one) and its approaches. */
  latest: { start_s: number; end_s: number; partial: boolean; approaches: KpiApproach[] } | null;
}

const byNumber = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

export function kpiIntersectionIds(kpis: TrafficKpis): string[] {
  const ids = new Set<string>();
  for (const window of kpis.windows) for (const entry of window.intersections) ids.add(entry.intersection_id);
  return [...ids].sort(byNumber);
}

/** The requested intersection if the report has it, else the first one (null for an empty report). */
export function pickIntersection(ids: string[], requested: string | null): string | null {
  return requested && ids.includes(requested) ? requested : ids[0] ?? null;
}

export function intersectionSeries(kpis: TrafficKpis, intersectionId: string): IntersectionSeries {
  const points: KpiPoint[] = [];
  for (const window of kpis.windows) {
    const entry = window.intersections.find((i) => i.intersection_id === intersectionId);
    if (!entry) continue;
    points.push({
      start_s: window.start_s, end_s: window.end_s, partial: window.partial,
      meanQueue: entry.mean_queue_vehicles, maxQueue: entry.max_queue_vehicles,
      arrivalRate: entry.arrival_rate_vph, throughput: entry.throughput_vph, meanDelay: entry.mean_delay_s,
    });
  }
  const complete = kpis.windows.filter((w) => !w.partial);
  const window = complete[complete.length - 1] ?? kpis.windows[kpis.windows.length - 1];
  const latest = window
    ? {
        start_s: window.start_s, end_s: window.end_s, partial: window.partial,
        approaches: window.approaches.filter((a) => a.intersection_id === intersectionId)
          .sort((a, b) => byNumber(a.approach_id, b.approach_id)),
      }
    : null;
  return { intersectionId, points, latest };
}
