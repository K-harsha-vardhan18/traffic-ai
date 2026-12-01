import { NavLink, Outlet } from 'react-router';
import { placeholder } from '../data/placeholder';
import { StatusBadge, SyntheticBadge, formatClock } from './ui';

const NAV = [
  { to: '/', label: 'Overview', end: true },
  { to: '/network', label: 'Network' },
  { to: '/runs', label: 'Runs' },
  { to: '/analytics', label: 'Analytics' },
];

const linkClass = ({ isActive }: { isActive: boolean }) =>
  `rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
    isActive
      ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
      : 'text-slate-600 hover:bg-slate-200 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white'
  }`;

export function Layout() {
  const { run, summary } = placeholder;
  return (
    <div className="min-h-screen md:grid md:grid-cols-[14rem_1fr]">
      <aside className="border-b border-slate-200 bg-white px-4 py-3 md:sticky md:top-0 md:h-screen md:border-r md:border-b-0 md:py-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center gap-2 md:mb-6">
          <span className="grid size-8 place-items-center rounded-lg bg-slate-900 text-xs font-bold text-white dark:bg-slate-100 dark:text-slate-900" aria-hidden>
            TA
          </span>
          <div>
            <p className="text-sm font-semibold leading-tight">Traffic AI</p>
            <p className="text-xs text-slate-500 dark:text-slate-400">Control center</p>
          </div>
        </div>
        <nav aria-label="Main" className="mt-3 flex gap-1 overflow-x-auto md:mt-0 md:flex-col">
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} className={linkClass}>
              {item.label}
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="min-w-0">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white/80 px-4 py-3 backdrop-blur md:px-6 dark:border-slate-800 dark:bg-slate-900/80">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium">Run</span>
            <code className="rounded bg-slate-100 px-1.5 py-0.5 text-xs dark:bg-slate-800">{run.run_id.slice(0, 8)}</code>
            <span className="text-slate-500 dark:text-slate-400">
              {run.scenario_id} · seed {run.seed}
            </span>
            <StatusBadge status={run.status} />
          </div>
          <div className="flex items-center gap-3">
            <span className="text-sm tabular-nums text-slate-600 dark:text-slate-300">
              t = {formatClock(summary.simulation_time_s)} / {formatClock(run.duration_s)}
            </span>
            <SyntheticBadge />
          </div>
        </header>
        <main className="px-4 py-6 md:px-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
