import { useEffect, useState } from 'react';
import type { GameReplay, GameUpdate } from '../contracts';
import { JunctionView } from './JunctionView';
import { formatClock } from './ui';

const SECONDARY = 'rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800';
export const seconds = (value: number) => `${Math.round(value).toLocaleString('en')} s`;

export function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs text-slate-600 dark:text-slate-400">{label}</p>
      <p className="text-xl font-semibold tabular-nums sm:text-2xl">{value}</p>
    </div>
  );
}

/** Both sides of a finished round next to each other (decision 0027). */
export function Replay({ replay, player }: { replay: GameReplay; player: string }) {
  const last = replay.player.length - 1;
  const [at, setAt] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(4);
  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(() => setAt((n) => Math.min(last, n + 1)), 1000 / speed);
    return () => window.clearInterval(timer);
  }, [playing, speed, last]);
  useEffect(() => { if (at >= last) setPlaying(false); }, [at, last]);
  const side = (name: string, frame: GameUpdate, delay: number, label: string) => (
    <div>
      <p className="mb-1 flex justify-between text-sm"><span className="font-medium">{name}</span><span className="tabular-nums">{seconds(delay)}</span></p>
      <JunctionView frame={frame} secondMs={1000 / speed} label={label} />
    </div>
  );
  return (
    <section className="mt-6" aria-label="Replay">
      <h3 className="mb-2 text-sm font-semibold">Replay: same cars, two ways to run the signals</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        {side(player, replay.player[at], replay.player[at].delay_s.player, `Replay of the junction: ${player}`)}
        {side('AI', replay.ai[at], replay.ai[at].delay_s.ai, 'Replay of the junction: AI')}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button type="button" className={`${SECONDARY} w-20`} onClick={() => { if (at >= last) setAt(0); setPlaying(!playing); }}>
          {playing ? 'Pause' : 'Play'}
        </button>
        <input type="range" min={0} max={last} value={at} aria-label="Time in the round" className="min-w-40 flex-1"
               onChange={(e) => setAt(Number(e.target.value))} />
        <span className="text-sm tabular-nums">{formatClock(replay.player[at].time_s)}</span>
        <label className="text-sm">Speed{' '}
          <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))} className="rounded-md border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-950">
            {[1, 2, 4, 8].map((n) => <option key={n} value={n}>{n}x</option>)}
          </select>
        </label>
      </div>
    </section>
  );
}
