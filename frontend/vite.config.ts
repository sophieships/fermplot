import { readFileSync } from 'node:fs';
import path from 'node:path';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// BACKEND_URL overrides the non-docker target so two checkouts can run their own dev stack on
// one host.
const backend =
  process.env.DOCKER_ENV === 'true'
    ? 'http://backend:8000'
    : (process.env.BACKEND_URL ?? 'http://localhost:8100');

// The browser journey serves the build with `vite preview` in place of the nginx image, so
// preview reads the image's header file instead of keeping a copy that could drift.
function imageHeaders(): Record<string, string> {
  const file = path.resolve(__dirname, '../docker/frontend/security-headers.conf');
  const lines = readFileSync(file, 'utf8').matchAll(/^add_header (\S+) "([^"]*)" always;$/gm);
  const headers = Object.fromEntries(Array.from(lines, ([, name, value]) => [name, value]));
  if (Object.keys(headers).length === 0) throw new Error(`No headers read from ${file}`);
  return { ...headers, 'Referrer-Policy': 'strict-origin-when-cross-origin' };
}

export default defineConfig(({ isPreview }) => ({
  plugins: [react()],
  // Discovering the writer on the first export makes Vite reload before the download starts.
  optimizeDeps: { include: ['write-excel-file/universal-single-thread'] },
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  server: {
    port: Number(process.env.PORT ?? 3000),
    proxy: { '/api': { target: backend, changeOrigin: true } },
  },
  preview: isPreview ? { headers: imageHeaders() } : undefined,
  build: {
    manifest: true,
    rolldownOptions: {
      output: {
        // A chunk that builds a schema runs after Zod's chunk, not after the entry, so
        // zod-config.ts must live in Zod's chunk to run first.
        codeSplitting: {
          groups: [
            { name: 'zod', test: /[\\/](node_modules[\\/]zod[\\/]|src[\\/]zod-config\.ts$)/ },
            // Compress the shell dependencies together without pulling in route-only modules.
            { name: 'vendor', tags: ['$initial'], test: /node_modules.*\.m?js$/ },
          ],
        },
      },
    },
  },
}));
