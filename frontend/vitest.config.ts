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
          setupFiles: ['./src/__tests__/setup.node.ts'],
          environment: 'node',
          include: ['src/**/*.test.ts', 'eslint-rules/*.test.mjs'],
        },
      },
      {
        extends: true,
        test: {
          name: 'dom',
          setupFiles: ['./src/__tests__/setup.dom.ts'],
          environment: 'happy-dom',
          include: ['src/**/*.test.tsx'],
          // The shared CI runners run DOM tests up to 13x slower than a laptop, which puts the
          // slowest past the 5 s default; a test that hangs still fails.
          testTimeout: 20_000,
        },
      },
    ],
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/**/*.test.{ts,tsx}', 'src/**/__tests__/**', 'src/**/*.d.ts'],
      reporter: ['text-summary', 'lcov'],
    },
    globals: true,
    maxWorkers,
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
});
