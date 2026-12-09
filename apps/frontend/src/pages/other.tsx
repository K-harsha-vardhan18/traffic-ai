import { Link } from 'react-router';
import { ComingSoon } from '../components/ui';

export function Analytics() {
  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Analytics</h1>
      <ComingSoon step="Plan phase 4" title="Traffic analytics and spillback detection">
        Delay, throughput and spillback indicators per intersection will appear here once the
        analytics steps are built.
      </ComingSoon>
    </div>
  );
}

export function NotFound() {
  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">Page not found</h1>
      <Link to="/" className="text-sm text-sky-700 underline dark:text-sky-400">Back to the overview</Link>
    </div>
  );
}
