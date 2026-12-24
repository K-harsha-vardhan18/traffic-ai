import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, createRound, fetchReplay, fetchRound, sendGameCommand } from '../api';
import type { GameReplay, GameRound, GameUpdate } from '../contracts';
import { closeMessage } from './useLiveRun';

export interface GameState {
  phase: 'idle' | 'preparing' | 'ready' | 'running' | 'over';
  round: GameRound | null;
  frame: GameUpdate | null;
  replay: GameReplay | null;
  error: string | null;
}

const IDLE: GameState = { phase: 'idle', round: null, frame: null, replay: null, error: null };
const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** One round at a time: prepares it, follows its WebSocket and fetches the result (decision 0027). */
export function useGame(onOver: (round: GameRound) => void) {
  const [state, setState] = useState<GameState>(IDLE);
  const active = useRef<{ round: GameRound; socket: WebSocket } | null>(null);
  const attempt = useRef(0);
  const report = useRef(onOver);
  report.current = onOver;

  const leave = useCallback(() => {
    attempt.current += 1;
    const game = active.current;
    active.current = null;
    if (!game) return;
    game.socket.onclose = null;
    game.socket.onmessage = null;
    game.socket.close();
    void sendGameCommand(game.round.game_id, 'abandon').catch(() => undefined);    // it may just have ended
    report.current({ ...game.round, status: 'abandoned' });              // leaving a round is giving it up
  }, []);

  // Leaving the page gives the round up, so that the next one can start at once.
  useEffect(() => {
    window.addEventListener('pagehide', leave);
    return () => { window.removeEventListener('pagehide', leave); leave(); };
  }, [leave]);

  const start = useCallback(async (roundNumber: number, speed: 1 | 2) => {
    leave();
    const mine = attempt.current;
    setState({ ...IDLE, phase: 'preparing' });
    let round: GameRound;
    try {
      round = await createRound(roundNumber, speed);
    } catch (error) {
      if (mine === attempt.current) setState({ ...IDLE, error: message(error) });
      return;
    }
    if (mine !== attempt.current) {                       // left while it was being prepared
      void sendGameCommand(round.game_id, 'abandon').catch(() => undefined);
      return;
    }
    const { protocol, host } = window.location;
    const socket = new WebSocket(`${protocol === 'https:' ? 'wss' : 'ws'}://${host}/v1/games/${round.game_id}/live`);
    active.current = { round, socket };
    setState({ ...IDLE, phase: 'ready', round });
    socket.onmessage = (event) => {
      const frame = JSON.parse(event.data) as GameUpdate;
      setState((s) => ({ ...s, frame, phase: frame.status === 'ready' ? 'ready' : frame.status === 'running' ? 'running' : 'over' }));
    };
    socket.onclose = async (event) => {
      active.current = null;
      if (event.code !== 1000) {
        setState((s) => ({ ...s, phase: 'over', error: closeMessage(event.code, event.reason) }));
        return;
      }
      try {
        const final = await fetchRound(round.game_id);
        if (mine !== attempt.current) return;
        report.current(final);
        setState((s) => ({ ...s, phase: 'over', round: final }));
        if (final.status !== 'completed') return;
        const replay = await fetchReplay(round.game_id);
        if (mine === attempt.current) setState((s) => ({ ...s, replay }));
      } catch (error) {
        if (mine === attempt.current) setState((s) => ({ ...s, phase: 'over', error: message(error) }));
      }
    };
  }, [leave]);

  const send = useCallback(async (action: 'end_green' | 'abandon') => {
    const game = active.current;
    if (!game) return;
    try {
      await sendGameCommand(game.round.game_id, action);
    } catch (error) {
      // 409: the light had just changed, or the round had just ended. The next picture shows it.
      if (!(error instanceof ApiError && error.status === 409)) setState((s) => ({ ...s, error: message(error) }));
    }
  }, []);

  return { state, start, send };
}
