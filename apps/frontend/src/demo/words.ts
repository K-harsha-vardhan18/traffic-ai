// How the demo names and introduces the recordings; the numbers come from the files.
export const REPOSITORY = 'https://github.com/K-harsha-vardhan18/traffic-ai';
export const REPORT = `${REPOSITORY}/blob/main/docs/results/step-28/report.md`;

export const CONTROLLERS: Record<string, string> = {
  predictive: 'AI (predictive)',
  actuated: 'Actuated (SUMO)',
  webster: 'Webster (fixed plan)',
  fixed_time: 'Fixed times',
};

export const SCENARIOS: Record<string, { title: string; about: string; outcome: string }> = {
  grid: {
    title: 'Grid, 12 signals',
    about: 'A network of 3 x 4 junctions with left-turn lanes and random traffic.',
    outcome: 'The AI was best here: ahead of both others on all 20 test seeds.',
  },
  varied: {
    title: 'Corridor, 3 signals',
    about: 'One main road with random traffic: a rush, short surges, sometimes a broken-down car.',
    outcome: 'No clear difference between the AI and actuated signals. Both are far ahead of fixed times.',
  },
  'grid-jam': {
    title: 'Overloaded grid, 12 signals',
    about: 'The same grid with two to three times the traffic, more than it can carry.',
    outcome: 'The AI lost to Webster’s fixed plan here. Its lead over actuated signals is not certain.',
  },
};
