import { useNavigate } from 'react-router';
import { Card } from '../components/ui';
import { recordings, testResults } from './files';
import { CONTROLLERS, REPORT, SCENARIOS } from './words';

const MUTED = 'text-sm text-slate-600 dark:text-slate-400';

/** The recordings, each next to the average that really counts. */
export function Runs() {
  const navigate = useNavigate();
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Runs</h1>
        <p className={`max-w-prose ${MUTED}`}>
          Nine recorded hours. One hour is only an example: it was chosen because the differences between its controllers are
          typical, but its traffic can be busier or quieter than usual. The average over 20 other random traffic patterns,
          kept aside for the final test, says how good a controller is.
        </p>
      </div>
      {Object.entries(SCENARIOS).map(([scenario, { title, about, outcome }]) => (
        <Card key={scenario} title={title}>
          <p className={MUTED}>{about}</p>
          <div className="relative mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-600 dark:text-slate-400">
                <tr>
                  <th className="py-2 pr-4 font-medium">Signals controlled by</th>
                  <th className="py-2 pr-4 text-right font-medium">Delay per car, this hour</th>
                  <th className="py-2 pr-4 text-right font-medium">Average of 20 test runs</th>
                  <th className="py-2"><span className="sr-only">Open</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {recordings.filter(({ run }) => run.scenario_id === scenario).map(({ run, mean_delay_s }) => {
                  const average = testResults[scenario][run.controller_type];
                  return (
                    <tr key={run.run_id}>
                      <td className="py-2 pr-4">{CONTROLLERS[run.controller_type]}</td>
                      <td className="py-2 pr-4 text-right tabular-nums">{mean_delay_s.toFixed(1)} s</td>
                      <td className="py-2 pr-4 text-right font-medium tabular-nums">{average.mean_delay_s.toFixed(1)} s</td>
                      <td className="py-2 text-right">
                        <button type="button" onClick={() => navigate(`/network?run=${run.run_id}`)} aria-label={`Watch ${CONTROLLERS[run.controller_type]}, ${title}`}
                                className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
                          Watch
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-sm">{outcome}</p>
        </Card>
      ))}
      <p className={MUTED}>
        All six controllers, both driving models and the uncertainties:{' '}
        <a href={REPORT} target="_blank" rel="noreferrer" className="underline">the full report</a>.
      </p>
    </div>
  );
}
