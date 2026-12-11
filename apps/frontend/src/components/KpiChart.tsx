// One line chart over KPI windows: x = window end (simulated seconds), one point per window.
// A null value leaves a gap; a partial window is drawn as a hollow point.

export interface KpiSeries {
  label: string;
  colour: string;
  values: (number | null)[];
  dashed?: boolean;
}

const niceMax = (value: number) => {
  if (value <= 0) return 1;
  const step = 10 ** Math.floor(Math.log10(value));
  return Math.ceil(value / step) * step;
};

const fmt = (value: number) => (value >= 1000 ? `${(value / 1000).toFixed(value % 1000 ? 1 : 0)}k` : String(Math.round(value)));

export function KpiChart({ title, unit, ends, partial, series }: {
  title: string; unit: string; ends: number[]; partial: boolean[]; series: KpiSeries[];
}) {
  const width = 640;
  const height = 200;
  const pad = { top: 10, right: 14, bottom: 24, left: 40 };
  const t0 = 0;
  const t1 = Math.max(1, ...ends);
  const yMax = niceMax(Math.max(0, ...series.flatMap((s) => s.values.filter((v): v is number => v !== null))));
  const x = (t: number) => pad.left + ((t - t0) / (t1 - t0)) * (width - pad.left - pad.right);
  const y = (v: number) => height - pad.bottom - (v / yMax) * (height - pad.top - pad.bottom);
  const yTicks = [0, yMax / 2, yMax];
  const xTicks = [...new Set([t0, Math.round(t1 / 2), t1])];

  // Consecutive non-null values form one polyline segment.
  const segments = (values: (number | null)[]) => {
    const out: string[] = [];
    let current: string[] = [];
    values.forEach((v, i) => {
      if (v === null) { if (current.length) out.push(current.join(' ')); current = []; return; }
      current.push(`${x(ends[i])},${y(v)}`);
    });
    if (current.length) out.push(current.join(' '));
    return out;
  };

  return (
    <figure>
      <svg viewBox={`0 0 ${width} ${height}`} className="h-auto w-full" role="img"
           aria-label={`${title}, ${ends.length} windows up to t=${t1} s`}>
        {yTicks.map((tick) => (
          <g key={tick}>
            <line x1={pad.left} x2={width - pad.right} y1={y(tick)} y2={y(tick)}
                  className="stroke-slate-200 dark:stroke-slate-800" />
            <text x={pad.left - 6} y={y(tick)} textAnchor="end" dominantBaseline="middle"
                  className="fill-slate-500 text-[10px]">{fmt(tick)}</text>
          </g>
        ))}
        {xTicks.map((t) => (
          <text key={t} x={x(t)} y={height - 6} textAnchor="middle" className="fill-slate-500 text-[10px]">
            {Math.round(t)} s
          </text>
        ))}
        {series.map((s) => (
          <g key={s.label} data-series={s.label}>
            {segments(s.values).map((points, i) => (
              <polyline key={i} fill="none" strokeWidth={2} strokeLinejoin="round" stroke={s.colour}
                        strokeDasharray={s.dashed ? '5 4' : undefined} points={points} />
            ))}
            {s.values.map((v, i) => v === null ? null : (
              <circle key={i} cx={x(ends[i])} cy={y(v)} r={3} stroke={s.colour} strokeWidth={1.5}
                      fill={partial[i] ? 'white' : s.colour}>
                <title>{`${s.label}: ${v.toFixed(1)} ${unit} (window ending ${ends[i]} s${partial[i] ? ', partial' : ''})`}</title>
              </circle>
            ))}
          </g>
        ))}
      </svg>
      <figcaption className="mt-2 flex flex-wrap gap-4 text-xs text-slate-600 dark:text-slate-300">
        {series.map((s) => (
          <span key={s.label} className="flex items-center gap-1.5">
            <span className="h-0.5 w-4 rounded" style={{ backgroundColor: s.colour }} />
            {s.label} ({unit})
          </span>
        ))}
      </figcaption>
    </figure>
  );
}
