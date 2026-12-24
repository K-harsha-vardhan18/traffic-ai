import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { JunctionView } from '../components/JunctionView';
import { Card, formatClock } from '../components/ui';
import type { GameReplay, GameRound, GameUpdate } from '../contracts';
import { EMPTY_TALLY, LAST_ROUND, LONGEST_GREEN_S, PAIRS, SHORTEST_GREEN_S, TALLY_KEY, addResult, averageDelays, greenPair,
  parseRound, parseTally, randomRound, roundsPlayed, standing, type Tally } from '../data/game';
import { useGame } from '../live/useGame';

const RESULTS_URL = 'https://github.com/K-harsha-vardhan18/traffic-ai/blob/main/docs/results/step-28/report.md';
const MUTED = 'text-sm text-slate-600 dark:text-slate-400';
const PRIMARY = 'rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-700 disabled:opacity-40 dark:bg-slate-100 dark:text-slate-900 dark:hover:bg-white';
const SECONDARY = 'rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800';
const seconds = (value: number) => `${Math.round(value).toLocaleString('en')} s`;

function readTally(): Tally {
  try { return parseTally(window.localStorage.getItem(TALLY_KEY)); } catch { return EMPTY_TALLY; }
}

export function Play() {
  const [tally, setTally] = useState(readTally);
  const change = useCallback((update: (tally: Tally) => Tally) => {
    const next = update(readTally());         // read again: another tab may have played too
    try { window.localStorage.setItem(TALLY_KEY, JSON.stringify(next)); } catch { /* storage is off: this visit only */ }
    setTally(next);
  }, []);
  const onOver = useCallback((round: GameRound) => {
    const { result } = round;
    if (result) change((t) => addResult(t, result));
    else if (round.status === 'abandoned') change((t) => ({ ...t, abandoned: t.abandoned + 1 }));
  }, [change]);
  const { state, start, send } = useGame(onOver);
  const { phase, round, frame, replay, error } = state;
  const playing = phase === 'ready' || phase === 'running';

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-4">
      {/* While playing, the junction and the button must fit on one screen, also on a phone. */}
      <div className={playing ? 'sr-only' : undefined}>
        <h1 className="text-xl font-semibold">Beat the AI</h1>
        <p className={`mt-1 max-w-prose ${MUTED}`}>
          Run one junction for three minutes. The AI runs the same junction with the same cars. The side whose cars lose
          less time in total wins.
        </p>
      </div>
      {error && <p role="alert" className="rounded-lg border border-rose-300 bg-rose-50 px-3 py-2 text-sm text-rose-800 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300">{error}</p>}
      {playing && frame && round
        ? <Playing round={round} frame={frame} running={phase === 'running'} send={send} />
        : (
          <>
            {phase === 'over' && round && <Outcome round={round} replay={replay} />}
            <StartForm busy={phase === 'preparing' || playing} last={round?.round_number ?? null} onStart={start} />
          </>
        )}
      {!playing && (
        <div className="grid items-start gap-4 md:grid-cols-2">
          <TallyCard tally={tally} onClear={() => change(() => EMPTY_TALLY)} />
          <About />
        </div>
      )}
    </div>
  );
}

function StartForm({ busy, last, onStart }: { busy: boolean; last: number | null; onStart: (round: number, speed: 1 | 2) => void }) {
  const [text, setText] = useState('');
  const [speed, setSpeed] = useState<1 | 2>(1);
  const typed = parseRound(text);
  const wrong = text.trim() !== '' && typed === null;
  const submit = (event: FormEvent) => { event.preventDefault(); if (!busy && !wrong) onStart(typed ?? randomRound(), speed); };
  return (
    <Card title={last === null ? 'Start a round' : 'Play another round'}>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-sm">
          Round number (optional)
          <input value={text} onChange={(e) => setText(e.target.value)} inputMode="numeric" placeholder="random" aria-invalid={wrong}
                 aria-describedby="round-hint" className="w-36 rounded-md border border-slate-300 bg-white px-2 py-2 dark:border-slate-700 dark:bg-slate-950" />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Speed
          <select value={speed} onChange={(e) => setSpeed(e.target.value === '2' ? 2 : 1)}
                  className="rounded-md border border-slate-300 bg-white px-2 py-2 dark:border-slate-700 dark:bg-slate-950">
            <option value={1}>Real time (3 min)</option>
            <option value={2}>Double (1½ min)</option>
          </select>
        </label>
        <button type="submit" disabled={busy || wrong} className={PRIMARY}>{busy ? 'Preparing traffic…' : 'Start'}</button>
        {last !== null && !busy && (
          <button type="button" className={SECONDARY} onClick={() => onStart(last, speed)}>Round {last} again</button>
        )}
      </form>
      <p id="round-hint" className={`mt-3 ${wrong ? 'text-sm text-rose-700 dark:text-rose-400' : MUTED}`}>
        {wrong ? `A round number is a whole number from 1 to ${LAST_ROUND}.` : 'The same number gives the same cars, so friends can compare.'}
      </p>
    </Card>
  );
}

function Countdown() {
  const [left, setLeft] = useState(3);
  useEffect(() => {
    const timer = window.setInterval(() => setLeft((n) => Math.max(1, n - 1)), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className="absolute inset-0 grid place-items-center rounded-lg bg-slate-950/50" aria-live="assertive">
      <span className="text-7xl font-bold text-white tabular-nums">{left}</span>
    </div>
  );
}

function Playing({ round, frame, running, send }: {
  round: GameRound; frame: GameUpdate; running: boolean; send: (action: 'end_green' | 'abandon') => void;
}) {
  const pair = greenPair(frame.signals);
  const [pressedFor, setPressedFor] = useState<string | null>(null);       // the green that was ended
  const pressed = pair !== null && pressedFor === pair;
  useEffect(() => { if (pair === null) setPressedFor(null); }, [pair]);
  const can = running && pair !== null && !pressed;
  const press = useCallback(() => { if (can) { setPressedFor(pair); send('end_green'); } }, [can, pair, send]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // On another button or a link, the space bar keeps its usual meaning.
      const target = event.target as HTMLElement;
      if (event.code !== 'Space' || (target.closest('button, a, input, select') && !target.closest('[data-end-green]'))) return;
      event.preventDefault();
      if (!event.repeat) press();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [press]);

  const green = frame.green_s ?? 0;
  const status = !running ? 'Get ready' : pair === null ? 'The light is changing…'
    : pressed && green < SHORTEST_GREEN_S ? `Changes after ${SHORTEST_GREEN_S} s of green`
      : `Green for ${PAIRS[pair]}`;
  return (
    <Card>
      <div className="mb-1 grid grid-cols-3 gap-2 text-center">
        <Figure label="Your delay" value={seconds(frame.delay_s.player)} />
        <Figure label="Time left" value={formatClock(frame.duration_s - frame.time_s)} />
        <Figure label="AI's delay" value={seconds(frame.delay_s.ai)} />
      </div>
      <p className="mb-2 text-center text-sm font-medium">{standing(frame.delay_s)}</p>
      <div className="relative">
        <JunctionView frame={frame} secondMs={1000 / round.speed} label={`Your junction from above. ${status}.`} fit />
        {!running && <Countdown />}
      </div>
      <div className="mt-3 flex flex-col items-center gap-2">
        <div className="flex w-full max-w-md items-center justify-between text-sm">
          <span aria-live="polite">{status}</span>
          <span className="tabular-nums">{pair === null ? '' : `${Math.round(green)} of ${LONGEST_GREEN_S} s`}</span>
        </div>
        <div className="h-1.5 w-full max-w-md overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800" aria-hidden>
          <div className="h-full rounded-full bg-emerald-500" style={{ width: `${pair === null ? 0 : Math.min(100, (100 * green) / LONGEST_GREEN_S)}%` }} />
        </div>
        <button type="button" data-end-green disabled={!can} onClick={press}
                className="mt-1 w-full max-w-md touch-manipulation rounded-xl bg-emerald-700 px-6 py-4 text-lg font-semibold text-white hover:bg-emerald-600 disabled:bg-slate-300 disabled:text-slate-500 dark:disabled:bg-slate-800 dark:disabled:text-slate-500">
          End this green
        </button>
        <p className={`text-center ${MUTED}`}>Or press the space bar. Yellow and the other roads’ green follow by themselves.</p>
        {frame.waiting_to_enter > 0 && <p className="text-sm">{frame.waiting_to_enter} more waiting outside: their road is full.</p>}
        <button type="button" className="text-sm underline" onClick={() => send('abandon')}>Give up round {round.round_number}</button>
      </div>
    </Card>
  );
}

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs text-slate-600 dark:text-slate-400">{label}</p>
      <p className="text-xl font-semibold tabular-nums sm:text-2xl">{value}</p>
    </div>
  );
}

const TITLE = { player: 'You beat the AI', ai: 'The AI wins', draw: 'A draw' };

function Outcome({ round, replay }: { round: GameRound; replay: GameReplay | null }) {
  const { result } = round;
  if (!result) {
    return <Card title={round.status === 'failed' ? 'The round stopped because of an error' : `Round ${round.round_number} was given up`}><p className={MUTED}>It does not count.</p></Card>;
  }
  const { player, ai, winner } = result;
  const gap = Math.abs(player.total_delay_s - ai.total_delay_s);
  return (
    <Card>
      <h2 className="text-2xl font-semibold">{TITLE[winner]}</h2>
      <p className={`mt-1 ${MUTED}`}>
        Round {round.round_number}, {player.cars} cars.{' '}
        {winner === 'draw' ? 'Both sides lost the same time.' : `${winner === 'player' ? 'Your' : 'The AI’s'} cars lost ${seconds(gap)} less in total.`}
      </p>
      <div className="mt-4 grid grid-cols-2 gap-4">
        {([['You', player], ['AI', ai]] as const).map(([name, side]) => (
          <div key={name}>
            <Figure label={`${name}: total delay`} value={seconds(side.total_delay_s)} />
            <p className={MUTED}>{(side.total_delay_s / Math.max(1, side.cars)).toFixed(1)} s per car</p>
          </div>
        ))}
      </div>
      {round.forecast_model === null && (
        <p className="mt-4 text-sm">The AI’s forecast model could not be loaded. In this round it expected the traffic of the last minute to go on.</p>
      )}
      {replay ? <Replay key={round.game_id} replay={replay} /> : <p className={`mt-4 ${MUTED}`}>Loading the replay…</p>}
    </Card>
  );
}

function Replay({ replay }: { replay: GameReplay }) {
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
  const side = (name: ReactNode, frame: GameUpdate, delay: number, label: string) => (
    <div>
      <p className="mb-1 flex justify-between text-sm"><span className="font-medium">{name}</span><span className="tabular-nums">{seconds(delay)}</span></p>
      <JunctionView frame={frame} secondMs={1000 / speed} label={label} />
    </div>
  );
  return (
    <section className="mt-6" aria-label="Replay">
      <h3 className="mb-2 text-sm font-semibold">Replay: same cars, two ways to run the signals</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        {side('You', replay.player[at], replay.player[at].delay_s.player, 'Replay of your junction')}
        {side('AI', replay.ai[at], replay.ai[at].delay_s.ai, 'Replay of the AI’s junction')}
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

function TallyCard({ tally, onClear }: { tally: Tally; onClear: () => void }) {
  const average = averageDelays(tally);
  const rounds = roundsPlayed(tally);
  return (
    <Card title="Your rounds so far" action={rounds + tally.abandoned > 0 && <button type="button" className="text-sm underline" onClick={onClear}>Clear</button>}>
      {average ? (
        <table className="w-full text-sm tabular-nums">
          <thead><tr className="text-left text-slate-600 dark:text-slate-400"><th className="font-normal"><span className="sr-only">Side</span></th><th className="font-normal">Rounds won</th><th className="font-normal">Average delay</th></tr></thead>
          <tbody>
            <tr><th className="py-1 text-left font-medium">You</th><td>{tally.won}</td><td>{seconds(average.player)}</td></tr>
            <tr><th className="py-1 text-left font-medium">AI</th><td>{tally.lost}</td><td>{seconds(average.ai)}</td></tr>
          </tbody>
        </table>
      ) : <p className={MUTED}>No finished round yet.</p>}
      <p className={`mt-3 ${MUTED}`}>
        {tally.drawn > 0 && `${tally.drawn} drawn. `}{tally.abandoned > 0 && `${tally.abandoned} given up, not counted. `}
        One round can be luck; the average over several says more. Kept in this browser only.
      </p>
    </Card>
  );
}

function About() {
  return (
    <Card title="Who are you playing against?">
      <div className={`flex flex-col gap-2 ${MUTED}`}>
        <p>
          The project’s complete controller. Every 5 seconds it reads its road sensors, forecasts the arriving cars with its
          trained model and tries many signal plans. It sees sensor counts only; you see every car, all the time.
        </p>
        <p>
          In 40 test rounds it was level with a simple rule that never looks away, and clearly better than fixed signals.
          Better forecasts did not visibly help it on a single junction.
        </p>
        <p><a className="underline" href={RESULTS_URL} target="_blank" rel="noreferrer">How good is the AI overall?</a></p>
      </div>
    </Card>
  );
}
