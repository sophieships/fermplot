import path from 'node:path';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    environment: 'happy-dom',
    globals: true,
    minWorkers: 1,
    maxWorkers: 2,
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
