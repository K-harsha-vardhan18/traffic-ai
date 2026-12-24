import { useEffect, useState } from 'react';
import { Figure, Replay, seconds } from '../components/Replay';
import { Card } from '../components/ui';
import type { GameReplay, GameRound } from '../contracts';
import { fetchRound } from './files';
import { REPOSITORY } from './words';

const MUTED = 'text-sm text-slate-600 dark:text-slate-400';
const NAME = 'Careful rule';

/** Playing needs the simulator, so the demo shows one recorded round. */
export function Play() {
  const [recorded, setRecorded] = useState<{ round: GameRound; replay: GameReplay } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { fetchRound().then(setRecorded).catch((e: Error) => setError(e.message)); }, []);
  const result = recorded?.round.result;
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-4">
      <div>
        <h1 className="text-xl font-semibold">Beat the AI</h1>
        <p className={`mt-1 max-w-prose ${MUTED}`}>
          In this game you run one junction for three minutes, and the AI runs the same junction with the same cars. The side
          whose cars lose less time in total wins. Playing needs the traffic simulator, so this demo shows a recorded round.{' '}
          <a href={`${REPOSITORY}#beat-the-ai`} target="_blank" rel="noreferrer" className="underline">Play it on your computer</a>
        </p>
      </div>
      {error && <p role="alert" className="text-sm text-rose-700 dark:text-rose-400">{error}</p>}
      {!recorded && !error && <p className={MUTED}>Loading the round…</p>}
      {recorded && result && (
        <Card title={`Round ${recorded.round.round_number}, ${result.player.cars} cars`}>
          <div className="grid grid-cols-2 gap-4">
            <Figure label={`${NAME}: total delay`} value={seconds(result.player.total_delay_s)} />
            <Figure label="AI: total delay" value={seconds(result.ai.total_delay_s)} />
          </div>
          <p className={`mt-3 max-w-prose ${MUTED}`}>
            The player here is a simple rule and not a person: it sees every car, never looks away, and ends a green once nobody
            is near the line and somebody waits. Over 40 rounds it was level with the AI, and this is a typical one.
          </p>
          <Replay replay={recorded.replay} player={NAME} />
        </Card>
      )}
    </div>
  );
}
