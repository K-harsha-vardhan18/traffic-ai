// Chart data for the Forecasts page from a ForecastReport (decision 0018).
// Type-only imports: tests/frontend-forecasts.test.mjs runs this file directly with Node.
import type { ForecastReport } from '../contracts';

export const HORIZONS_S = [15, 30, 45, 60];

export interface ForecastPoint {
  time_s: number;              // the moment the forecast is for: issue time + horizon
  expected: number;            // vehicles arriving in the horizon_s seconds before time_s
  low: number;
  high: number;
  actual: number | null;       // null while time_s is still ahead
}

export interface ApproachForecast {
  laneId: string;
  points: ForecastPoint[];
  latest: ForecastPoint | null;    // the newest forecast
  checked: ForecastPoint | null;   // the newest one whose real number is known
}

const byNumber = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

const horizonEntry = (report: ForecastReport, horizonS: number) =>
  report.horizons.find((h) => h.horizon_s === horizonS) ?? null;

export function forecastIntersectionIds(report: ForecastReport): string[] {
  return [...new Set(report.horizons.flatMap((h) => h.lanes.map((lane) => lane.intersection_id)))].sort(byNumber);
}

/** The requested horizon if it is one the model has, else the longest one. */
export function pickHorizon(requested: string | null): number {
  const value = Number(requested);
  return HORIZONS_S.includes(value) ? value : HORIZONS_S[HORIZONS_S.length - 1];
}

/**
 * Every approach of an intersection, drawn at the time each forecast was for.
 * `lastS` keeps only that many seconds before the report's time (and everything after it).
 */
export function approachForecasts(report: ForecastReport, horizonS: number, intersectionId: string,
                                  lastS: number | null = null): ApproachForecast[] {
  const from = lastS === null ? -Infinity : report.simulation_time_s - lastS;
  return (horizonEntry(report, horizonS)?.lanes ?? [])
    .filter((lane) => lane.intersection_id === intersectionId)
    .sort((a, b) => byNumber(a.lane_id, b.lane_id))
    .map((lane) => {
      const all = report.issued_at_s.map((issued, i) => ({
        time_s: issued + horizonS, expected: lane.expected[i], low: lane.low[i], high: lane.high[i], actual: lane.actual[i],
      }));
      const known = all.filter((p) => p.actual !== null);
      return {
        laneId: lane.lane_id,
        points: all.filter((p) => p.time_s >= from),
        latest: all[all.length - 1] ?? null,
        checked: known[known.length - 1] ?? null,
      };
    });
}

export const forecastScores = (report: ForecastReport, horizonS: number) => horizonEntry(report, horizonS)?.scores ?? null;

/** What a reader should know before trusting the figures; null when there is nothing special. */
export function trafficNote(traffic: ForecastReport['traffic']): string | null {
  if (traffic === 'other') {
    return 'The model was not trained on this scenario. With only cars and heavy traffic (medium, high) '
      + 'it usually expects too few vehicles, and its range is too narrow.';
  }
  if (traffic === 'training') {
    return 'The model was trained on this scenario and seed, so its errors here look smaller than they are for new traffic.';
  }
  return null;
}
