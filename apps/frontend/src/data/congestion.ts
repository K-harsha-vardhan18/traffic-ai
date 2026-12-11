// Congestion indicators (plan step 16, decision 0011): green / yellow / red from queue thresholds.
// No imports: tests/frontend-congestion.test.mjs runs this file directly with Node.

export type CongestionLevel = 'free' | 'busy' | 'congested';

/**
 * Thresholds on one incoming lane's queue (halted vehicles, as in TrafficObservation).
 * A queued vehicle takes about 7.5 m (5 m car + 2.5 m gap), so the corridor's shortest
 * incoming lane (250 m) stores about 33 vehicles: yellow from about a quarter of that,
 * red from about half. See docs/decisions/0011-congestion-indicators.md.
 */
export const CONGESTION_THRESHOLDS = { busyFrom: 8, congestedFrom: 16 } as const;

export const CONGESTION_LEVELS: { level: CongestionLevel; label: string; range: string; colour: string }[] = [
  { level: 'free', label: 'Free flow', range: `0–${CONGESTION_THRESHOLDS.busyFrom - 1}`, colour: '#16a34a' },
  { level: 'busy', label: 'Busy', range: `${CONGESTION_THRESHOLDS.busyFrom}–${CONGESTION_THRESHOLDS.congestedFrom - 1}`, colour: '#f59e0b' },
  { level: 'congested', label: 'Congested', range: `${CONGESTION_THRESHOLDS.congestedFrom}+`, colour: '#dc2626' },
];

const RANK: Record<CongestionLevel, number> = { free: 0, busy: 1, congested: 2 };

export function congestionLevel(queueVehicles: number): CongestionLevel {
  if (!Number.isFinite(queueVehicles) || queueVehicles < 0) throw new RangeError(`invalid queue length: ${queueVehicles}`);
  if (queueVehicles >= CONGESTION_THRESHOLDS.congestedFrom) return 'congested';
  if (queueVehicles >= CONGESTION_THRESHOLDS.busyFrom) return 'busy';
  return 'free';
}

export function levelInfo(level: CongestionLevel) {
  return CONGESTION_LEVELS[RANK[level]];
}

export interface QueuedLane { lane_id: string; intersection_id: string; queue_length_vehicles: number }

export interface IntersectionCongestion {
  intersectionId: string;
  level: CongestionLevel;
  worstLaneId: string;
  worstQueue: number;        // veh, the longest incoming-lane queue: it sets the level
  totalQueue: number;        // veh, summed over incoming lanes (shown, not used for the level)
}

/**
 * One entry per intersection that has lanes. The level is that of the worst incoming lane:
 * one blocked approach is congestion even when the other approaches are empty, which a
 * total would hide. Sorted by intersection id (numeric).
 */
export function intersectionCongestion(lanes: QueuedLane[]): IntersectionCongestion[] {
  const byId = new Map<string, IntersectionCongestion>();
  for (const lane of lanes) {
    const queue = lane.queue_length_vehicles;
    const entry = byId.get(lane.intersection_id);
    if (!entry) {
      byId.set(lane.intersection_id, {
        intersectionId: lane.intersection_id, level: congestionLevel(queue),
        worstLaneId: lane.lane_id, worstQueue: queue, totalQueue: queue,
      });
      continue;
    }
    entry.totalQueue += queue;
    if (queue > entry.worstQueue) {
      entry.worstQueue = queue;
      entry.worstLaneId = lane.lane_id;
      entry.level = congestionLevel(queue);
    }
  }
  return [...byId.values()].sort((a, b) => a.intersectionId.localeCompare(b.intersectionId, undefined, { numeric: true }));
}

/** How many intersections are at each level. */
export function congestionCounts(entries: IntersectionCongestion[]): Record<CongestionLevel, number> {
  const counts: Record<CongestionLevel, number> = { free: 0, busy: 0, congested: 0 };
  for (const entry of entries) counts[entry.level] += 1;
  return counts;
}
