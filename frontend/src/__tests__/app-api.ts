import { onTestFinished, vi } from 'vitest';
import type { Principal } from '@/lib/api/endpoints/auth';
import { getQueryClient } from '@/lib/query-client';
import { refusal, stubApiFetch } from './fetch-stub';
import { principalFixture } from './fixtures/principal';
import { sessionCapabilities } from './session-capabilities-fixture';

const workspace = {
  id: '00000000-0000-0000-0000-000000000100',
  slug: 'lab',
  name: 'Lab',
  role: 'admin',
};

export const currentCatalogue = {
  stale: false,
  pilot_plan: 'current',
  recompute: {
    status: 'sweeping',
    generation: null,
    pending_experiments: 0,
    pending_cells: 0,
    failed_cells: 0,
    blocked_reason: null,
  },
} as const;

/**
 * Answers what the shell reads on every page, for tests that render the whole app. `user: null`
 * is a visitor with no session. A page's own reads stay pending until the test answers them.
 */
export function stubAppApi({ user = {} }: { user?: Partial<Principal> | null } = {}) {
  const api = stubApiFetch();
  api.on('get', /^\/api\//, () => new Promise<Response>(() => undefined));
  api.on(
    'get',
    '/api/auth/me',
    user
      ? principalFixture({ workspaces: [workspace], active_workspace: workspace, ...user })
      : refusal(401, 'Missing session token')
  );
  api.on('get', '/api/auth/demo', { available: false });
  api.on(
    'get',
    '/api/capabilities',
    sessionCapabilities({
      workspaceId: workspace.id,
      capabilities: { reports: { enabled: true, operations: ['reports.read'] } },
    })
  );
  api.on('get', '/api/catalogue-status', currentCatalogue);
  // A refused session sends the browser itself to sign-in, which would leave the test page.
  const assign = vi.spyOn(window.location, 'assign').mockImplementation(() => undefined);
  onTestFinished(() => {
    assign.mockRestore();
    // The app keeps one client for the page's lifetime.
    getQueryClient().clear();
  });
  return api;
}
