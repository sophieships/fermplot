import path from 'node:path';
import { defineConfig } from 'vitest/config';

// Four workers measured 43 s -> 25 s for the same 1,526 tests on the 12-core
// reference host. Hosted runners and smaller machines set VITEST_MAX_WORKERS;
// `make ci-frontend CI_VITEST_WORKERS=2` forwards it.
const maxWorkers = Number(process.env.VITEST_MAX_WORKERS ?? 4);

export default defineConfig({
  test: {
    // Two projects sharing this config. Node is the default for `.test.ts`: parsers,
    // schemas, endpoint serializers and numeric helpers need no browser globals, and
    // initialising happy-dom for every file was a third of the lane. Component and
    // hook files (`.test.tsx`) get happy-dom; a `.test.ts` file that touches the DOM
    // (or imports a module that does) opts in with a `// @vitest-environment happy-dom`
    // docblock, and one that forgets fails on the missing global rather than silently
    // running against a browser it does not need.
    workspace: [
      {
        extends: true,
        test: { name: 'node', environment: 'node', include: ['src/**/*.test.ts'] },
      },
      {
        extends: true,
        test: { name: 'dom', environment: 'happy-dom', include: ['src/**/*.test.tsx'] },
      },
    ],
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
