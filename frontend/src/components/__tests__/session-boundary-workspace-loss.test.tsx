import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { useMatch } from '@tanstack/react-router';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { type ApiFetchStub, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { inRouter, routerAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { SessionBoundary } from '@/components/session-boundary';
import { LoginForm } from '@/features/auth/components/login-form';
import { apiClient } from '@/lib/api/client';
import type { Principal, WorkspaceAccess } from '@/lib/api/endpoints/auth';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { setAuthMode } from '@/lib/auth-mode';
import { AuthProvider, useCurrentUser } from '@/providers/auth-provider';

const lost: WorkspaceAccess = {
  id: '00000000-0000-0000-0000-000000000100',
  slug: 'hidden',
  name: 'Hidden Lab',
  role: 'admin',
};
const other: WorkspaceAccess = {
  id: '00000000-0000-0000-0000-000000000101',
  slug: 'other',
  name: 'Other Lab',
  role: 'admin',
};
const third: WorkspaceAccess = {
  id: '00000000-0000-0000-0000-000000000102',
  slug: 'third',
  name: 'Third Lab',
  role: 'viewer',
};

function principal(workspaces: WorkspaceAccess[], active: WorkspaceAccess | null): Principal {
  return principalFixture({
    roles: ['admin'],
    workspaces,
    active_workspace: active,
    context_required: workspaces.length > 1 && active === null,
  });
}

let api: ApiFetchStub;

const lostWorkspaceRequests = () =>
  api
    .requestsTo('get', '/api/runs')
    .filter(({ headers }) => headers.get('X-Workspace-ID') === lost.id);

function RunsPage(): React.ReactElement {
  const { isWorkspaceReady } = useCurrentUser();
  const runs = useQuery({
    queryKey: ['runs'],
    enabled: isWorkspaceReady,
    queryFn: ({ signal }) => runsAPI.list(undefined, { signal }),
  });
  return <p>{isWorkspaceReady ? runs.data?.runs[0].name : 'Choose a workspace'}</p>;
}

function Page(): React.ReactElement {
  const signIn = useMatch({ from: '/_auth/login', shouldThrow: false });
  return signIn ? (
    <LoginForm />
  ) : (
    <SessionBoundary>
      <RunsPage />
    </SessionBoundary>
  );
}

async function renderSession(afterLoss: Principal) {
  api.on('get', '/api/auth/me', inTurn<Principal>(principal([lost], lost), afterLoss));
  const router = await routerAt('/runs/run-1');
  const visited: string[] = [];
  router.history.subscribe(({ location }) => {
    visited.push(location.href);
  });
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <AuthProvider>
        <Page />
      </AuthProvider>
    </QueryClientProvider>,
    { wrapper: inRouter(router, undefined, '__root__') }
  );
  return { router, visited };
}

beforeEach(() => {
  vi.clearAllMocks();
  setAuthMode('jwt');
  api = stubApiFetch();
  api.on('get', '/api/auth/demo', { available: false });
  api.on('post', '/api/auth/logout', new Response(null, { status: 204 }));
  api.on('get', '/api/runs', ({ headers }) =>
    headers.get('X-Workspace-ID') === lost.id
      ? refusal(404, { code: 'workspace_not_found' })
      : { runs: [runListItemFixture({ name: 'Run list' })], total: 1, limit: 50, offset: 0 }
  );
  apiClient.setActiveWorkspace(null);
});

it('signs out a user left with no workspace and stays on sign-in', async () => {
  const { router, visited } = await renderSession(principal([], null));

  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 50));

  expect(router.state.location.pathname).toBe('/login');
  expect(visited.slice(visited.indexOf('/login') + 1)).toEqual([]);
  expect(lostWorkspaceRequests()).toHaveLength(1);
  expect(api.requestsTo('post', '/api/auth/logout')).toHaveLength(1);
  expect(apiClient.getActiveWorkspace()).toBeNull();
  expect(localStorage.removeItem).toHaveBeenCalledWith(
    `fermplot.workspace.${principal([], null).id}`
  );
  expect(screen.queryByText(/Hidden Lab/)).toBeNull();
});

it.each([
  ['the remaining workspace', principal([other], other), 'Run list', other.id],
  ['the workspace picker', principal([other, third], null), 'Choose a workspace', null],
])('moves a user who still has workspaces to %s', async (_label, afterLoss, shown, active) => {
  const { router, visited } = await renderSession(afterLoss);

  await waitFor(() => expect(router.state.location.pathname).toBe('/runs'));
  expect(await screen.findByText(shown)).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 50));

  expect(visited).toEqual(['/runs']);
  expect(router.history.length).toBe(1);
  expect(lostWorkspaceRequests()).toHaveLength(1);
  const { headers } = api.lastRequest('get', '/api/auth/me');
  expect(headers.has('X-Workspace-ID')).toBe(false);
  expect(api.requestsTo('post', '/api/auth/logout')).toHaveLength(0);
  expect(apiClient.getActiveWorkspace()).toBe(active);
  expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${afterLoss.id}`);
  expect(screen.queryByText(/Hidden Lab/)).toBeNull();
});
