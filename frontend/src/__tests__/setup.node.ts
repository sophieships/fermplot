import { beforeEach, vi } from 'vitest';
import { setAuthMode } from '@/lib/auth-mode';

beforeEach(() => setAuthMode('disabled'));

global.fetch = vi.fn((input: RequestInfo | URL) => {
  const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
  return Promise.reject(
    new Error(`Unexpected fetch to "${url}". Mock fetch or the relevant API seam in this test.`)
  );
});
