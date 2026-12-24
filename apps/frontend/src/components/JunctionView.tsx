import { useEffect, useRef } from 'react';
import type { GameCar, GameUpdate, Road } from '../contracts';
import { carsBetween, carsOutOfSight } from '../data/game';

// The junction from above, drawn from the cars' real positions (decision 0027). Metres, y pointing north.
const VISIBLE_M = 170;          // of the shorter side of the picture
const LANE_M = 3.2;
const STOP_LINE_M = 7.2;        // from the middle, as SUMO builds this junction
const SIGNAL = { green: '#22c55e', yellow: '#facc15', red: '#ef4444' };
const PAINT: Record<string, string[]> = {
  car: ['#e2e8f0', '#93c5fd', '#fca5a5', '#cbd5e1', '#fdba74', '#a7f3d0'],
  truck: ['#c4b5fd'],
  bus: ['#fde047'],
};
const WIDTH_M = { car: 1.9, truck: 2.5, bus: 2.5 };

/** The same car has the same colour on both sides. */
function paint(car: GameCar): string {
  const colours = PAINT[car.type];
  let hash = 0;
  for (const letter of car.car_id) hash = (hash * 31 + letter.charCodeAt(0)) >>> 0;
  return colours[hash % colours.length];
}

function draw(g: CanvasRenderingContext2D, width: number, height: number, cars: GameCar[], frame: GameUpdate) {
  const scale = Math.min(width, height) / VISIBLE_M;
  const halfWidth = width / scale / 2; const halfHeight = height / scale / 2;
  g.save();
  g.fillStyle = '#365314';
  g.fillRect(0, 0, width, height);
  g.translate(width / 2, height / 2);
  g.scale(scale, -scale);                               // metres, north up

  // Roads: two lanes each, a wider middle, a dashed line between the directions.
  g.fillStyle = '#475569';
  g.fillRect(-halfWidth, -LANE_M, 2 * halfWidth, 2 * LANE_M);
  g.fillRect(-LANE_M, -halfHeight, 2 * LANE_M, 2 * halfHeight);
  g.fillRect(-LANE_M - 1.6, -LANE_M - 1.6, 2 * LANE_M + 3.2, 2 * LANE_M + 3.2);
  g.strokeStyle = '#cbd5e1';
  g.lineWidth = 0.25;
  g.setLineDash([3, 3]);
  g.beginPath();
  for (const sign of [-1, 1]) {
    g.moveTo(sign * STOP_LINE_M, 0); g.lineTo(sign * halfWidth, 0);
    g.moveTo(0, sign * STOP_LINE_M); g.lineTo(0, sign * halfHeight);
  }
  g.stroke();
  g.setLineDash([]);

  // Stop lines in the colour of the signal, on the side cars drive on, with a lamp beside the road.
  const line = (road: Road, x: number, y: number, across: boolean) => {
    g.fillStyle = SIGNAL[frame.signals[road]];
    if (across) g.fillRect(x, y - 0.6, LANE_M, 1.2); else g.fillRect(x - 0.6, y, 1.2, LANE_M);
    g.beginPath();
    g.arc(across ? x + (x < 0 ? -2.6 : LANE_M + 2.6) : x, across ? y : y + (y < 0 ? -2.6 : LANE_M + 2.6), 1.9, 0, 2 * Math.PI);
    g.fill();
  };
  line('north', -LANE_M, STOP_LINE_M, true);
  line('south', 0, -STOP_LINE_M, true);
  line('west', -STOP_LINE_M, -LANE_M, false);
  line('east', STOP_LINE_M, 0, false);

  for (const car of cars) {
    const w = WIDTH_M[car.type];
    g.save();
    g.translate(car.x_m, car.y_m);
    g.rotate((-car.heading_deg * Math.PI) / 180);       // the front is at the origin, the car behind it
    g.fillStyle = paint(car);
    g.beginPath();
    g.roundRect(-w / 2, -car.length_m, w, car.length_m, 0.5);
    g.fill();
    g.fillStyle = '#0f172acc';                          // windscreen
    g.fillRect(-w / 2 + 0.25, car.type === 'car' ? -2 : -1.2, w - 0.5, 0.8);
    g.restore();
  }
  g.restore();

  // Longer queues than the picture shows.
  g.font = `600 ${Math.max(11, 4 * scale)}px system-ui, sans-serif`;
  g.textBaseline = 'middle';
  const more = carsOutOfSight(cars, halfWidth, halfHeight);
  const pad = Math.max(8, 3 * scale); const beside = 9 * scale;
  const label = (road: Road, x: number, y: number, align: CanvasTextAlign) => {
    if (!more[road]) return;
    g.textAlign = align;
    g.fillStyle = '#f8fafc';
    g.fillText(`+${more[road]}`, x, y);
  };
  label('north', width / 2 - beside, pad + 6, 'right');
  label('south', width / 2 + beside, height - pad - 6, 'left');
  label('west', pad, height / 2 + beside, 'left');
  label('east', width - pad, height / 2 - beside, 'right');
}

/**
 * Shows the latest frame; cars glide there from the one before within `secondMs`, so the cars are up to one
 * simulated second behind. The signals are not: a light turns before the cars react to it.
 */
export function JunctionView({ frame, secondMs, label, fit = false }: {
  frame: GameUpdate; secondMs: number; label: string; fit?: boolean;     // fit: leave room for the button below
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const shown = useRef<{ before: GameCar[]; frame: GameUpdate; since: number }>({ before: frame.cars, frame, since: 0 });

  useEffect(() => {
    const last = shown.current.frame;
    if (last === frame) return;
    // Only from one second to the next: a jump in the replay, or another round, does not glide.
    const next = last.game_id === frame.game_id && last.side === frame.side && frame.time_s - last.time_s === 1;
    shown.current = { before: next ? last.cars : frame.cars, frame, since: performance.now() };
  }, [frame]);

  useEffect(() => {
    let request = 0;
    const paintOnce = () => {
      const element = canvas.current; const g = element?.getContext('2d');
      if (element && g) {
        const ratio = window.devicePixelRatio || 1;
        const width = Math.round(element.clientWidth * ratio); const height = Math.round(element.clientHeight * ratio);
        if (element.width !== width || element.height !== height) { element.width = width; element.height = height; }
        const { before, frame: latest, since } = shown.current;
        draw(g, width, height, carsBetween(before, latest.cars, (performance.now() - since) / secondMs), latest);
      }
      request = requestAnimationFrame(paintOnce);
    };
    request = requestAnimationFrame(paintOnce);
    return () => cancelAnimationFrame(request);
  }, [secondMs]);

  return (
    <canvas ref={canvas} role="img" aria-label={label}
            className={`block w-full rounded-lg ${fit ? 'h-[calc(100svh-27rem)] min-h-56 md:h-[calc(100svh-21rem)]' : 'aspect-square sm:aspect-[3/2]'}`} />
  );
}
