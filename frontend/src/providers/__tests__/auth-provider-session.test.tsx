import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '@/lib/api/client';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import type { Principal } from '@/lib/validation/auth.schema';
import { AuthProvider, useCurrentUser } from '../auth-provider';

vi.mock('@/lib/api/endpoints/auth', () => ({
  authAPI: {
    me: vi.fn(),
    logout: vi.fn(),
  },
}));

const toastMocks = vi.hoisted(() => ({ error: vi.fn() }));
vi.mock('sonner', () => ({ toast: toastMocks }));

const navigationMocks = vi.hoisted(() => ({
  pathname: '/runs',
  search: '',
  replace: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  usePathname: () => navigationMocks.pathname,
  useRouter: () => ({ replace: navigationMocks.replace }),
  useSearchParams: () => new URLSearchParams(navigationMocks.search),
}));

const workspace = {
  id: '00000000-0000-0000-0000-000000000100',
  slug: 'lab',
  name: 'Lab',
  role: 'admin',
};

function principal(): Principal {
  return {
    id: '00000000-0000-0000-0000-000000000202',
    display_name: 'Ada',
    principal_type: 'user',
    roles: ['admin'],
    email: 'ada@example.com',
    platform_roles: [],
    workspaces: [workspace],
    active_workspace: workspace,
    catalogue_stale: false,
    demo: false,
    example_workspace_id: null,
    context_required: false,
  };
}

function Probe(): React.ReactElement {
  const { principal: current, isAuthenticated, isLoading, signIn, signOut } = useCurrentUser();
  return (
    <div>
      <p>
        {isLoading
          ? 'loading'
          : isAuthenticated
            ? `signed in as ${current?.display_name}`
            : 'anonymous'}
      </p>
      <button type="button" onClick={() => signIn(principal())}>
        Seed
      </button>
      <button type="button" onClick={() => void signOut()}>
        Sign out
      </button>
    </div>
  );
}

function renderProvider() {
  const queryClient = createTestQueryClient();
  queryClient.setQueryData(['runs'], [{ id: 'cached' }]);
  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <Probe />
      </AuthProvider>
    </QueryClientProvider>
  );
  return { queryClient };
}

describe('AuthProvider sessions', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'jwt');
    navigationMocks.pathname = '/runs';
    navigationMocks.search = '';
    apiClient.setActiveWorkspace(null);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    cleanup();
  });

  it('seeds the principal from signIn without another /auth/me call', async () => {
    vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));
    navigationMocks.pathname = '/login';
    renderProvider();
    expect(await screen.findByText('anonymous')).toBeInTheDocument();
    vi.mocked(authAPI.me).mockClear();

    await userEvent.click(screen.getByRole('button', { name: 'Seed' }));

    expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();
    expect(authAPI.me).not.toHaveBeenCalled();
    expect(apiClient.getActiveWorkspace()).toBe(workspace.id);
  });

  it('signs out: logout, cache cleared, workspace forgotten, /login', async () => {
    vi.mocked(authAPI.me).mockResolvedValue(principal());
    vi.mocked(authAPI.logout).mockResolvedValue(null);
    const { queryClient } = renderProvider();
    expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    await waitFor(() => expect(screen.getByText('anonymous')).toBeInTheDocument());
    expect(authAPI.logout).toHaveBeenCalledTimes(1);
    expect(queryClient.getQueryData(['runs'])).toBeUndefined();
    expect(apiClient.getActiveWorkspace()).toBeNull();
    expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${principal().id}`);
    expect(navigationMocks.replace).toHaveBeenCalledWith('/login');
  });

  it('keeps the session and says so when logout fails', async () => {
    vi.mocked(authAPI.me).mockResolvedValue(principal());
    vi.mocked(authAPI.logout).mockRejectedValue(new APIError(503, 'Unavailable'));
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const { queryClient } = renderProvider();
    expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    await waitFor(() =>
      expect(toastMocks.error).toHaveBeenCalledWith(expect.stringMatching(/couldn't sign out/i))
    );
    expect(screen.getByText('signed in as Ada')).toBeInTheDocument();
    expect(queryClient.getQueryData(['runs'])).toEqual([{ id: 'cached' }]);
    expect(apiClient.getActiveWorkspace()).toBe(workspace.id);
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });

  it('drops a late identity-load rejection that lands after signIn', async () => {
    let rejectLoad: (error: Error) => void = () => undefined;
    vi.mocked(authAPI.me).mockImplementation(
      (_workspaceId, config) =>
        new Promise((_resolve, reject) => {
          rejectLoad = reject;
          config?.signal?.addEventListener('abort', () => reject(config.signal?.reason));
        })
    );
    navigationMocks.pathname = '/login';
    renderProvider();
    expect(await screen.findByText('loading')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Seed' }));
    expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();

    rejectLoad(new APIError(401, 'Unauthorized'));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.getByText('signed in as Ada')).toBeInTheDocument();
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });

  it('routes a 401 on a workspace route to /login under jwt mode', async () => {
    vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));
    navigationMocks.pathname = '/runs';
    navigationMocks.search = 'tab=data';

    renderProvider();

    await waitFor(() =>
      expect(navigationMocks.replace).toHaveBeenCalledWith('/login?next=%2Fruns%3Ftab%3Ddata')
    );
  });

  it('leaves the quiet unauthenticated state outside jwt mode', async () => {
    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'disabled');
    vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));

    renderProvider();

    expect(await screen.findByText('anonymous')).toBeInTheDocument();
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });
});
