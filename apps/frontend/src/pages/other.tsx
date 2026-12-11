import { Link } from 'react-router';

export function NotFound() {
  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">Page not found</h1>
      <Link to="/" className="text-sm text-sky-700 underline dark:text-sky-400">Back to the overview</Link>
    </div>
  );
}
