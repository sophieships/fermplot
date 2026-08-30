import path from 'node:path';
import { defineConfig } from 'vitest/config';

// Four workers measured 43 s -> 25 s for the same 1,526 tests on the 12-core
// reference host. Hosted runners and smaller machines set VITEST_MAX_WORKERS;
// `make ci-frontend CI_VITEST_WORKERS=2` forwards it.
const maxWorkers = Number(process.env.VITEST_MAX_WORKERS ?? 4);

export default defineConfig({
  test: {
    environment: 'happy-dom',
    globals: true,
    minWorkers: 1,
    maxWorkers,
    setupFiles: ['./src/features/runs/__tests__/setup.ts'],
  },
  // Tests that import a layout pull in `globals.css`. Vite would hand it to the project's
  // PostCSS config, whose `@tailwindcss/postcss` entry is not a plugin Vite's loader
  // accepts; no test asserts on compiled CSS, so run these files through an empty pipeline.
  css: {
    postcss: { plugins: [] },
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
});
