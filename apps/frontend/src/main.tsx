import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { RouterProvider, createBrowserRouter } from 'react-router';
import { demoPages } from '#demo/pages';
import { Layout } from './components/Layout';
import { Overview } from './pages/Overview';
import { Network } from './pages/Network';
import { Analytics } from './pages/Analytics';
import { Forecasts } from './pages/Forecasts';
import { NotFound } from './pages/other';
import { Play } from './pages/Play';
import { Runs } from './pages/Runs';
import './index.css';

const router = createBrowserRouter([
  {
    element: <Layout />,
    children: [
      { index: true, element: <Overview /> },
      { path: 'network', element: <Network /> },
      { path: 'runs', element: demoPages ? <demoPages.Runs /> : <Runs /> },
      { path: 'analytics', element: <Analytics /> },
      { path: 'forecasts', element: <Forecasts /> },
      { path: 'play', element: demoPages ? <demoPages.Play /> : <Play /> },
      { path: '*', element: <NotFound /> },
    ],
  },
], { basename: import.meta.env.BASE_URL });

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
