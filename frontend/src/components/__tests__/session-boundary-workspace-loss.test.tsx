import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { navigation } from '@/__tests__/navigation-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { SessionBoundary } from '@/components/session-boundary';
import { LoginForm } from '@/features/auth/components/login-form';
import { apiClient } from '@/lib/api/client';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import { setAuthMode } from '@/lib/auth-mode';
import type { Principal, WorkspaceAccess } from '@/lib/validation/auth.schema';
import { AuthProvider, useCurrentUser } from '@/providers/auth-provider';

vi.mock(
  '@/lib/api/endpoints/auth',
  () =>
    ({
      authAPI: { me: vi.fn(), logout: vi.fn(), login: vi.fn(), demoAvailability: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>
);
vi.mock('sonner', () => import('@/__tests__/toast-mock'));
vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));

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

const lostWorkspaceRequests = vi.fn();

function RunsPage(): React.ReactElement {
  const { isWorkspaceReady } = useCurrentUser();
  const runs = useQuery({
    queryKey: ['runs'],
    enabled: isWorkspaceReady,
    queryFn: async () => {
      if (apiClient.getActiveWorkspace() === lost.id) {
        lostWorkspaceRequests();
        throw new APIError(404, 'Not Found', { detail: { code: 'workspace_not_found' } });
      }
      return 'Run list';
    },
  });
  return <p>{isWorkspaceReady ? runs.data : 'Choose a workspace'}</p>;
}

function tree() {
  return navigation.pathname === '/login' ? (
    <LoginForm />
  ) : (
    <SessionBoundary>
      <RunsPage />
    </SessionBoundary>
  );
}

function renderSession(afterLoss: Principal) {
  vi.mocked(authAPI.me)
    .mockResolvedValueOnce(principal([lost], lost))
    .mockResolvedValueOnce(afterLoss);
  const client = createTestQueryClient();
  const app = () => (
    <QueryClientProvider client={client}>
      <AuthProvider>{tree()}</AuthProvider>
    </QueryClientProvider>
  );
  const view = render(app());
  navigation.replace.mockImplementation((href: string) => {
    const url = new URL(href, 'http://localhost');
    navigation.pathname = url.pathname;
    navigation.search = url.search.slice(1);
    if (navigation.replace.mock.calls.length < 10) setTimeout(() => view.rerender(app()), 0);
  });
}

function routesAfter(href: string): string[] {
  const routes = navigation.replace.mock.calls.map(([target]) => String(target));
  return routes.slice(routes.indexOf(href) + 1);
}

beforeEach(() => {
  vi.clearAllMocks();
  setAuthMode('jwt');
  vi.mocked(authAPI.demoAvailability).mockResolvedValue({ available: false });
  vi.mocked(authAPI.logout).mockResolvedValue(null);
  apiClient.setActiveWorkspace(null);
  navigation.pathname = '/runs/run-1';
});

it('signs out a user left with no workspace and stays on sign-in', async () => {
  renderSession(principal([], null));

  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 50));

  expect(navigation.pathname).toBe('/login');
  expect(routesAfter('/login')).toEqual([]);
  expect(lostWorkspaceRequests).toHaveBeenCalledTimes(1);
  expect(authAPI.logout).toHaveBeenCalledTimes(1);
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
  renderSession(afterLoss);

  await waitFor(() => expect(navigation.pathname).toBe('/runs'));
  expect(await screen.findByText(shown)).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 50));

  expect(navigation.replace.mock.calls).toEqual([['/runs']]);
  expect(lostWorkspaceRequests).toHaveBeenCalledTimes(1);
  expect(authAPI.me).toHaveBeenLastCalledWith(null, expect.anything());
  expect(authAPI.logout).not.toHaveBeenCalled();
  expect(apiClient.getActiveWorkspace()).toBe(active);
  expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${afterLoss.id}`);
  expect(screen.queryByText(/Hidden Lab/)).toBeNull();
});
