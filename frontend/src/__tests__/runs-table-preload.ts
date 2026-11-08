import { beforeAll } from 'vitest';

export function preloadRunsTable() {
  // next/dynamic would transform the table inside the first test's timeout.
  beforeAll(async () => {
    await import('@/features/runs/components/runs-table');
  });
}
