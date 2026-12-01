import { beforeAll } from 'vitest';

export function preloadRunsTable() {
  // Left to `dynamic`, the table would be transformed inside the first test's timeout.
  beforeAll(async () => {
    await import('@/features/runs/components/runs-table');
  });
}
