import path from 'node:path';
import { defineConfig } from 'vitest/config';

// Hosted runners and smaller machines set VITEST_MAX_WORKERS; `make ci-frontend
// CI_VITEST_WORKERS=2` forwards it.
const maxWorkers = Number(process.env.VITEST_MAX_WORKERS ?? 4);

export default defineConfig({
  test: {
    // Node is the default for `.test.ts`; a `.test.ts` file that touches the DOM opts in with
    // a `// @vitest-environment happy-dom` docblock.
    projects: [
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          include: ['src/**/*.test.ts', 'eslint-rules/*.test.mjs'],
        },
      },
      {
        extends: true,
        test: {
          name: 'dom',
          environment: 'happy-dom',
          include: ['src/**/*.test.tsx'],
          // The shared CI runners run DOM tests up to 13x slower than a laptop, which puts the
          // slowest past the 5 s default; a test that hangs still fails.
          testTimeout: 20_000,
        },
      },
    ],
    globals: true,
    maxWorkers,
    setupFiles: ['./src/features/runs/__tests__/setup.ts'],
  },
  // Tests that import a layout pull in `globals.css`, and Vite cannot load the project's
  // `@tailwindcss/postcss` plugin; no test asserts on compiled CSS.
  css: {
    postcss: { plugins: [] },
  },
  // Next's tsconfig sets `jsx: preserve`, which Vite's transform would otherwise inherit.
  oxc: {
    jsx: { runtime: 'automatic' },
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
});
