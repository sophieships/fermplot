import path from 'node:path';
import { defineConfig, mergeConfig } from 'vitest/config';
import baseConfig from './vitest.config';

const outDir = process.env.TEST_AUDIT_OUT;
if (!outDir || !path.isAbsolute(outDir)) {
  throw new Error('TEST_AUDIT_OUT must be an absolute directory path');
}

export default mergeConfig(
  baseConfig,
  defineConfig({
    test: {
      setupFiles: ['./scripts/test-audit/per-test-coverage.ts'],
      coverage: {
        enabled: true,
        provider: 'istanbul',
        exclude: ['src/**/*.test.{ts,tsx}', 'src/**/__tests__/**', 'src/**/__mocks__/**'],
        reporter: [],
        reportsDirectory: path.join(outDir, 'istanbul'),
      },
    },
  })
);
