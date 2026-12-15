// Predicted and real arrivals of one approach. Both are drawn at the time the forecast was for,
// so the lines can be compared directly. The band is the forecast's range.
import { useState, type KeyboardEvent, type PointerEvent } from 'react';
import type { ForecastPoint } from '../data/forecasts';
import { formatClock } from './ui';

// Checked for colour-blind readers and for contrast on both card backgrounds.
const PREDICTED = 'stroke-sky-600';
const REAL = 'stroke-orange-700 dark:stroke-orange-600';
const BAND = 'fill-sky-600/20 dark:fill-sky-600/30';
const AXIS_TEXT = 'fill-slate-500 text-[11px] dark:fill-slate-400';

const WIDTH = 640;
const HEIGHT = 200;
const PAD = { top: 12, right: 12, bottom: 24, left: 32 };

/** A round axis end that is not below `value` and halves to a whole number. */
export const niceMax = (value: number) =>
  [4, 6, 8, 10, 12, 16, 20, 24, 30, 40].find((n) => n >= value) ?? Math.ceil(value / 10) * 10;

export function ForecastLegend({ rangePercent }: { rangePercent: number }) {
  const line = (className: string) => (
    <svg width="16" height="4" aria-hidden><line x1="0" x2="16" y1="2" y2="2" strokeWidth="2" className={className} /></svg>
  );
  return (
    <div className="flex flex-wrap gap-4 text-xs text-slate-600 *:flex *:items-center *:gap-1.5 dark:text-slate-300">
      <span>{line(PREDICTED)}Predicted</span>
      <span><svg width="16" height="10" aria-hidden><rect width="16" height="10" rx="2" className={BAND} /></svg>Predicted range ({rangePercent}%)</span>
      <span>{line(REAL)}Real</span>
    </div>
  );
}

export function ForecastChart({ title, points, from, to, yMax, now, nowLabel }: {
  title: string; points: ForecastPoint[]; from: number; to: number; yMax: number; now: number; nowLabel: string;
}) {
  const [hovered, setHovered] = useState<number | null>(null);      // a time, so new data does not move it
  const x = (t: number) => PAD.left + ((t - from) / Math.max(1, to - from)) * (WIDTH - PAD.left - PAD.right);
  const y = (v: number) => HEIGHT - PAD.bottom - (v / yMax) * (HEIGHT - PAD.top - PAD.bottom);
  const line = (value: (p: ForecastPoint) => number | null) => points.flatMap((p) => {
    const v = value(p);
    return v === null ? [] : [`${x(p.time_s)},${y(v)}`];
  });
  const band = [...line((p) => p.high), ...line((p) => p.low).reverse()].join(' ');

  const index = hovered === null ? -1 : points.findIndex((p) => p.time_s === hovered);
  const point = points[index] ?? null;
  const onMove = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const position = ((event.clientX - box.left) / box.width) * WIDTH;
    const distance = (p: ForecastPoint) => Math.abs(x(p.time_s) - position);
    if (points.length) setHovered(points.reduce((best, p) => (distance(p) < distance(best) ? p : best)).time_s);
  };
  const onKey = (event: KeyboardEvent) => {
    const step = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0;
    if (!step || !points.length) return;
    event.preventDefault();
    const next = index < 0 ? points.length - 1 : Math.max(0, Math.min(points.length - 1, index + step));
    setHovered(points[next].time_s);
  };

  return (
    <figure className="relative">
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" tabIndex={0} aria-label={`${title}: predicted and real arrivals`}
           className="h-auto w-full touch-pan-y rounded focus-visible:outline-2 focus-visible:outline-sky-600"
           onPointerMove={onMove} onPointerLeave={() => setHovered(null)} onKeyDown={onKey} onBlur={() => setHovered(null)}>
        {[0, yMax / 2, yMax].map((tick) => (
          <g key={tick}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(tick)} y2={y(tick)} className="stroke-slate-200 dark:stroke-slate-800" />
            <text x={PAD.left - 6} y={y(tick)} textAnchor="end" dominantBaseline="middle" className={AXIS_TEXT}>{tick}</text>
          </g>
        ))}
        <text x={x(from)} y={HEIGHT - 6} className={AXIS_TEXT}>{formatClock(from)}</text>
        <text x={x((from + to) / 2)} y={HEIGHT - 6} textAnchor="middle" className={AXIS_TEXT}>{formatClock((from + to) / 2)}</text>
        <text x={x(to)} y={HEIGHT - 6} textAnchor="end" className={AXIS_TEXT}>{formatClock(to)}</text>
        <polygon data-series="range" points={band} className={BAND} />
        {now > from && now < to && (
          <g>
            <line x1={x(now)} x2={x(now)} y1={PAD.top} y2={HEIGHT - PAD.bottom} strokeDasharray="3 3" className="stroke-slate-400 dark:stroke-slate-500" />
            <text x={x(now) - 4} y={PAD.top + 6} textAnchor="end" className={AXIS_TEXT}>{nowLabel}</text>
          </g>
        )}
        <polyline data-series="predicted" points={line((p) => p.expected).join(' ')} fill="none" strokeWidth={2} strokeLinejoin="round" className={PREDICTED} />
        <polyline data-series="real" points={line((p) => p.actual).join(' ')} fill="none" strokeWidth={2} strokeLinejoin="round" className={REAL} />
        {point && <line x1={x(point.time_s)} x2={x(point.time_s)} y1={PAD.top} y2={HEIGHT - PAD.bottom} className="stroke-slate-500 dark:stroke-slate-300" />}
      </svg>
      {point && (
        <div role="status" style={{ left: `${(x(point.time_s) / WIDTH) * 100}%` }}
             className={`pointer-events-none absolute top-0 z-10 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs whitespace-nowrap shadow-md dark:border-slate-700 dark:bg-slate-800 ${
               x(point.time_s) > WIDTH / 2 ? '-ml-2 -translate-x-full' : 'ml-2'}`}>
          <p className="text-slate-500 dark:text-slate-400">until {formatClock(point.time_s)}</p>
          <p><strong className="tabular-nums">{point.expected.toFixed(1)}</strong> predicted ({point.low.toFixed(1)} – {point.high.toFixed(1)})</p>
          <p><strong className="tabular-nums">{point.actual ?? '–'}</strong> real{point.actual === null && ' (not known)'}</p>
        </div>
      )}
    </figure>
  );
}
