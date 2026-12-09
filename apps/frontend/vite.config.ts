import tailwindcss from '@tailwindcss/vite';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  // The dev server forwards API calls and the live WebSocket to the API (default: local uvicorn).
  const api = loadEnv(mode, '.', '').TRAFFIC_API_URL || 'http://127.0.0.1:8000';
  return {
    plugins: [tailwindcss()],
    server: {
      proxy: {
        '/v1': { target: api, ws: true, changeOrigin: true },
        '/healthz': { target: api, changeOrigin: true },
      },
    },
  };
});
