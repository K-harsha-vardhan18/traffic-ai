// Network layouts written by the simulation's generator (python -m traffic_simulation.layout).
// tests/test_network_layouts.py fails if these files drift from the generator's output.
import corridor from './networks/corridor-3.json';
import grid from './networks/grid-3x4-turns.json';

export interface LayoutNode { id: string; x: number; y: number; kind: 'signal' | 'boundary' }
export interface LayoutEdge { id: string; from: string; to: string; length_m: number; lanes: string[] }
export interface NetworkLayout {
  format: 'traffic-ai/network-layout@1';
  network_id: string;
  rows: number;
  columns: number;
  lanes_per_direction: number;
  nodes: LayoutNode[];
  edges: LayoutEdge[];
}

export const networks = {
  corridor: corridor as NetworkLayout,   // the network of low, medium, high and varied
  grid: grid as NetworkLayout,           // the grid scenario: 3 x 4 with left-turn lanes (decision 0024)
};
