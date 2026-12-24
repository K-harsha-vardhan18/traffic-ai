import tailwindcss from '@tailwindcss/vite';
import { defineConfig, loadEnv, type Plugin } from 'vite';

// The browser demo (decision 0028) is static files: every page needs one, so that its address opens directly.
const PAGES = ['network', 'runs', 'analytics', 'forecasts', 'play', '404'];
const demoPages: Plugin = {
  name: 'demo-pages',
  enforce: 'post',
  generateBundle(_, bundle) {
    const index = bundle['index.html'];
    if (index?.type !== 'asset') throw new Error('no index.html to copy');
    for (const page of PAGES) this.emitFile({ type: 'asset', fileName: `${page}.html`, source: index.source });
  },
};

export default defineConfig(({ mode, command }) => {
  const demo = mode === 'demo';
  // The dev server forwards API calls and the live WebSocket to the API (default: local uvicorn).
  const api = loadEnv(mode, '.', '').TRAFFIC_API_URL || 'http://127.0.0.1:8000';
  return {
    plugins: [tailwindcss(), ...(demo && command === 'build' ? [demoPages] : [])],
    base: demo ? '/traffic-ai/' : '/',
    build: demo ? { outDir: 'dist-demo' } : {},
    resolve: { alias: { '#demo': demo ? '/src/demo' : '/src/no-demo' } },
    server: {
      proxy: demo ? undefined : {
        '/v1': { target: api, ws: true, changeOrigin: true },
        '/healthz': { target: api, changeOrigin: true },
      },
    },
  };
});
