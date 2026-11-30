import path from 'node:path';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// BACKEND_URL overrides the non-docker target so two checkouts can run their own dev stack on
// one host.
const backend =
  process.env.DOCKER_ENV === 'true'
    ? 'http://backend:8000'
    : (process.env.BACKEND_URL ?? 'http://localhost:8100');

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  server: {
    host: true,
    port: Number(process.env.PORT ?? 3000),
    proxy: { '/api': { target: backend, changeOrigin: true } },
  },
});
