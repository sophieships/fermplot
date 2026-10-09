import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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
  },
}));

vi.mock('@/lib/dev-auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/dev-auth')>()),
  devPersonaSelectionEnabled: true,
}));

const navigationMocks = vi.hoisted(() => ({
  pathname: '/analytics/compare',
  search: '',
  autoComplete: true,
  replace: vi.fn((href: string) => {
    if (!navigationMocks.autoComplete) return;
    const url = new URL(href, 'http://localhost:3100');
    navigationMocks.pathname = url.pathname;
    navigationMocks.search = url.search.slice(1);
  }),
}));

vi.mock('next/navigation', () => ({
  usePathname: () => navigationMocks.pathname,
  useRouter: () => ({ replace: navigationMocks.replace }),
  useSearchParams: () => new URLSearchParams(navigationMocks.search),
}));

const principalId = '00000000-0000-0000-0000-000000000202';
const sandboxId = '00000000-0000-0000-0000-000000000100';
const companyId = '00000000-0000-0000-0000-000000000101';
const sandbox = {
  id: sandboxId,
  slug: 'development-sandbox',
  name: 'Development Sandbox',
  role: 'admin',
};
const company = {
  id: companyId,
  slug: 'fictional-company-history',
  name: 'Fictional Company History',
  role: 'admin',
};
let overlappingTransitions: Promise<PromiseSettledResult<void>[]> | null = null;
let unmountTransition: Promise<void> | null = null;
let personaUnmountTransition: Promise<void> | null = null;

function adminPrincipal(activeWorkspaceId: string | null): Principal {
  const activeWorkspace =
    [sandbox, company].find((workspace) => workspace.id === activeWorkspaceId) ?? null;
  return {
    id: principalId,
    display_name: 'Workspace Administrator',
    principal_type: 'user',
    roles: ['admin'],
    email: 'workspace-administrator@fermplot.local',
    platform_roles: ['admin'],
    workspaces: [sandbox, company],
    active_workspace: activeWorkspace,
    catalogue_stale: false,
    demo: false,
    example_workspace_id: null,
    context_required: activeWorkspace === null,
  };
}

function companyScientistPrincipal(): Principal {
  return {
    id: '00000000-0000-0000-0000-000000000201',
    display_name: 'Company Scientist',
    principal_type: 'user',
    roles: [],
    email: 'company-scientist@fermplot.local',
    platform_roles: [],
    workspaces: [{ ...company, role: 'scientist' }],
    active_workspace: { ...company, role: 'scientist' },
    catalogue_stale: false,
    demo: false,
    example_workspace_id: null,
    context_required: false,
  };
}

function rememberWorkspace(forPrincipalId: string, workspaceId: string): void {
  const entries: Record<string, string> = {
    'fermplot.workspace.last-principal': forPrincipalId,
    [`fermplot.workspace.${forPrincipalId}`]: workspaceId,
  };
  vi.mocked(localStorage.getItem).mockImplementation((key: string) => entries[key] ?? null);
}

function AuthProbe(): React.ReactElement {
  const { error, isLoading, isSwitching, principal, retry, selectDevPersona, selectWorkspace } =
    useCurrentUser();
  return (
    <div>
      <span>{isLoading ? 'loading' : (principal?.active_workspace?.name ?? 'choose')}</span>
      <span data-testid="switching">{isSwitching ? 'switching' : 'idle'}</span>
      {error && <span>{error.message}</span>}
      <button
        type="button"
        onClick={() => {
          void selectWorkspace(companyId).catch(() => undefined);
        }}
      >
        Select company
      </button>
      <button
        type="button"
        onClick={() => {
          void selectDevPersona('company-scientist').catch(() => undefined);
        }}
      >
        Select scientist
      </button>
      <button type="button" onClick={retry}>
        Retry identity
      </button>
      <button
        type="button"
        onClick={() => {
          overlappingTransitions = Promise.allSettled([
            selectWorkspace(companyId),
            selectDevPersona('company-scientist'),
          ]);
        }}
      >
        Start overlapping transitions
      </button>
      <button
        type="button"
        onClick={() => {
          unmountTransition = selectWorkspace(companyId);
          void unmountTransition.catch(() => undefined);
        }}
      >
        Start unmount transition
      </button>
      <button
        type="button"
        onClick={() => {
          personaUnmountTransition = selectDevPersona('company-scientist');
          void personaUnmountTransition.catch(() => undefined);
        }}
      >
        Start persona unmount transition
      </button>
    </div>
  );
}

function renderProvider() {
  const queryClient = createTestQueryClient();
  const providerTree = () => (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    </QueryClientProvider>
  );
  const rendered = render(providerTree());
  return {
    queryClient,
    rerender: () => rendered.rerender(providerTree()),
    unmount: rendered.unmount,
  };
}

describe('AuthProvider workspace resolution', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    navigationMocks.pathname = '/analytics/compare';
    navigationMocks.search = '';
    navigationMocks.autoComplete = true;
    overlappingTransitions = null;
    unmountTransition = null;
    personaUnmountTransition = null;
    vi.mocked(localStorage.getItem).mockReturnValue(null);
    apiClient.setActiveWorkspace(null);
    // biome-ignore lint/suspicious/noDocumentCookie: reset the dev-only session selector between tests.
    document.cookie = 'fermplot_dev_persona=; Max-Age=0; Path=/';
  });

  afterEach(() => {
    vi.useRealTimers();
    cleanup();
  });

  it('activates a remembered workspace with one request', async () => {
    rememberWorkspace(principalId, companyId);
    vi.mocked(authAPI.me).mockResolvedValueOnce(adminPrincipal(companyId));

    renderProvider();

    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(authAPI.me).toHaveBeenCalledTimes(1);
    expect(authAPI.me).toHaveBeenNthCalledWith(
      1,
      companyId,
      expect.objectContaining({ retry: { times: 1 } })
    );
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
  });

  it('asks without a workspace when nothing is remembered', async () => {
    vi.mocked(authAPI.me).mockResolvedValueOnce(adminPrincipal(null));

    renderProvider();

    expect(await screen.findByText('choose')).toBeInTheDocument();
    expect(authAPI.me).toHaveBeenCalledTimes(1);
    expect(authAPI.me).toHaveBeenNthCalledWith(
      1,
      null,
      expect.objectContaining({ retry: { times: 1 } })
    );
    expect(apiClient.getActiveWorkspace()).toBeNull();
  });

  it('discards a remembered workspace the server no longer accepts', async () => {
    const staleWorkspaceId = '00000000-0000-0000-0000-000000000199';
    rememberWorkspace(principalId, staleWorkspaceId);
    vi.mocked(authAPI.me)
      .mockRejectedValueOnce(new APIError(404, 'Not Found'))
      .mockResolvedValueOnce(adminPrincipal(null));

    renderProvider();

    expect(await screen.findByText('choose')).toBeInTheDocument();
    expect(authAPI.me).toHaveBeenNthCalledWith(
      2,
      null,
      expect.objectContaining({ retry: { times: 1 } })
    );
    expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${principalId}`);
    expect(localStorage.removeItem).toHaveBeenCalledWith('fermplot.workspace.last-principal');
    expect(apiClient.getActiveWorkspace()).toBeNull();
  });

  it('discards a remembered workspace the server answers for a different principal', async () => {
    rememberWorkspace(principalId, companyId);
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(companyScientistPrincipal())
      .mockResolvedValueOnce(adminPrincipal(null));

    renderProvider();

    expect(await screen.findByText('choose')).toBeInTheDocument();
    expect(authAPI.me).toHaveBeenCalledTimes(2);
    expect(localStorage.removeItem).toHaveBeenCalledWith('fermplot.workspace.last-principal');
    expect(localStorage.removeItem).not.toHaveBeenCalledWith(`fermplot.workspace.${principalId}`);
  });

  it('persists a selection only after the server returns the matching context', async () => {
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(null))
      .mockResolvedValueOnce(adminPrincipal(companyId));
    const user = userEvent.setup();
    navigationMocks.search = 'runs=old-run';
    const { queryClient } = renderProvider();
    queryClient.setQueryData(['runs', sandboxId], ['old workspace data']);
    await screen.findByText('choose');

    await user.click(screen.getByRole('button', { name: 'Select company' }));

    await waitFor(() => {
      expect(localStorage.setItem).toHaveBeenCalledWith(
        `fermplot.workspace.${principalId}`,
        companyId
      );
    });
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
    expect(queryClient.getQueryData(['runs', sandboxId])).toBeUndefined();
    expect(navigationMocks.replace).toHaveBeenCalledWith('/analytics/compare');
  });

  it('re-resolves and isolates state after selecting a development persona', async () => {
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockResolvedValueOnce(companyScientistPrincipal());
    const user = userEvent.setup();
    const { queryClient } = renderProvider();
    queryClient.setQueryData(['runs', sandboxId], ['old workspace data']);
    await screen.findByText('Development Sandbox');

    await user.click(screen.getByRole('button', { name: 'Select scientist' }));

    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(authAPI.me).toHaveBeenNthCalledWith(
      2,
      null,
      expect.objectContaining({ retry: { times: 1 } })
    );
    expect(document.cookie).toContain('fermplot_dev_persona=company-scientist');
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
    expect(queryClient.getQueryData(['runs', sandboxId])).toBeUndefined();
  });

  it('keeps the old scope blocked until a safe route commits', async () => {
    navigationMocks.pathname = '/runs/old-workspace-run';
    navigationMocks.autoComplete = false;
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockResolvedValueOnce(adminPrincipal(companyId));
    const user = userEvent.setup();
    const { rerender } = renderProvider();
    await screen.findByText('Development Sandbox');

    await user.click(screen.getByRole('button', { name: 'Select company' }));

    await waitFor(() => expect(navigationMocks.replace).toHaveBeenCalledWith('/runs'));
    expect(screen.getByTestId('switching')).toHaveTextContent('switching');
    expect(screen.getByText('Development Sandbox')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    expect(localStorage.setItem).not.toHaveBeenCalledWith(
      `fermplot.workspace.${principalId}`,
      companyId
    );

    navigationMocks.pathname = '/runs';
    rerender();

    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(screen.getByTestId('switching')).toHaveTextContent('idle');
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
  });

  it('clears run discovery filters before switching workspaces', async () => {
    navigationMocks.pathname = '/runs';
    navigationMocks.search =
      'program=Legacy+Program&site=Old+Site&model_key=old-model&tag=company-only';
    navigationMocks.autoComplete = false;
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockResolvedValueOnce(adminPrincipal(companyId));
    const user = userEvent.setup();
    renderProvider();
    await screen.findByText('Development Sandbox');

    await user.click(screen.getByRole('button', { name: 'Select company' }));

    await waitFor(() => expect(navigationMocks.replace).toHaveBeenCalledWith('/runs'));
  });

  it.each([
    ['/experiments/old-workspace-experiment', ''],
    ['/experiments', 'search=private-study&status=archived&page=2'],
  ])('clears experiment context when switching from %s', async (pathname, search) => {
    navigationMocks.pathname = pathname;
    navigationMocks.search = search;
    navigationMocks.autoComplete = false;
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockResolvedValueOnce(adminPrincipal(companyId));
    const user = userEvent.setup();
    const { rerender } = renderProvider();
    await screen.findByText('Development Sandbox');

    await user.click(screen.getByRole('button', { name: 'Select company' }));
    await waitFor(() => expect(navigationMocks.replace).toHaveBeenCalledWith('/experiments'));
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    navigationMocks.pathname = '/experiments';
    navigationMocks.search = '';
    rerender();
    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
  });

  it('rolls back a persona when safe navigation times out', async () => {
    navigationMocks.pathname = '/runs/old-workspace-run';
    navigationMocks.autoComplete = false;
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockResolvedValueOnce(companyScientistPrincipal())
      .mockResolvedValueOnce(adminPrincipal(sandboxId));
    renderProvider();
    await screen.findByText('Development Sandbox');
    vi.useFakeTimers();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Select scientist' }));
      await vi.waitFor(() => expect(navigationMocks.replace).toHaveBeenCalledWith('/runs'));
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.getByText('Unable to complete workspace navigation')).toBeInTheDocument();
    expect(screen.getByText('Development Sandbox')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    expect(document.cookie).toContain('fermplot_dev_persona=workspace-administrator');

    vi.useRealTimers();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Retry identity' }));

    expect(await screen.findByText('Development Sandbox')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
  });

  it('clears a pending persona when navigation throws synchronously', async () => {
    navigationMocks.pathname = '/runs/old-workspace-run';
    navigationMocks.autoComplete = false;
    navigationMocks.replace.mockImplementationOnce(() => {
      throw new Error('navigation unavailable');
    });
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockResolvedValueOnce(companyScientistPrincipal());
    const { rerender } = renderProvider();
    await screen.findByText('Development Sandbox');
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: 'Select scientist' }));

    expect(await screen.findByText('navigation unavailable')).toBeInTheDocument();
    expect(screen.getByText('Development Sandbox')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    expect(document.cookie).toContain('fermplot_dev_persona=workspace-administrator');

    navigationMocks.pathname = '/runs';
    rerender();
    expect(screen.getByText('Development Sandbox')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
  });

  it('settles overlapping selections and lets only the first transition activate', async () => {
    let resolveWorkspaceSelection: (principal: Principal) => void = () => undefined;
    const workspaceSelection = new Promise<Principal>((resolve) => {
      resolveWorkspaceSelection = resolve;
    });
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockReturnValueOnce(workspaceSelection);
    renderProvider();
    await screen.findByText('Development Sandbox');

    fireEvent.click(screen.getByRole('button', { name: 'Start overlapping transitions' }));

    await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(2));
    expect(document.cookie).not.toContain('fermplot_dev_persona=company-scientist');
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);

    await act(async () => {
      resolveWorkspaceSelection(adminPrincipal(companyId));
      await overlappingTransitions;
    });

    expect(overlappingTransitions).not.toBeNull();
    await expect(overlappingTransitions).resolves.toEqual([
      expect.objectContaining({ status: 'fulfilled' }),
      expect.objectContaining({ status: 'fulfilled' }),
    ]);
    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
    expect(authAPI.me).toHaveBeenCalledTimes(2);
  });

  it('uses the route committed while workspace validation is pending', async () => {
    let resolveWorkspaceSelection: (principal: Principal) => void = () => undefined;
    const workspaceSelection = new Promise<Principal>((resolve) => {
      resolveWorkspaceSelection = resolve;
    });
    navigationMocks.pathname = '/runs';
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockReturnValueOnce(workspaceSelection);
    const { rerender } = renderProvider();
    await screen.findByText('Development Sandbox');

    fireEvent.click(screen.getByRole('button', { name: 'Select company' }));
    await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(2));

    navigationMocks.pathname = '/analytics/compare';
    navigationMocks.search = 'runs=old-workspace-run';
    navigationMocks.autoComplete = false;
    rerender();
    await act(async () => {
      resolveWorkspaceSelection(adminPrincipal(companyId));
    });

    await waitFor(() => expect(navigationMocks.replace).toHaveBeenCalledWith('/analytics/compare'));
    expect(screen.getByTestId('switching')).toHaveTextContent('switching');
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);

    navigationMocks.search = '';
    rerender();

    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
  });

  it('rejects a pending transition when the provider unmounts', async () => {
    navigationMocks.pathname = '/runs/old-workspace-run';
    navigationMocks.autoComplete = false;
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockResolvedValueOnce(adminPrincipal(companyId));
    const { unmount } = renderProvider();
    await screen.findByText('Development Sandbox');

    fireEvent.click(screen.getByRole('button', { name: 'Start unmount transition' }));
    await waitFor(() => expect(navigationMocks.replace).toHaveBeenCalledWith('/runs'));
    expect(unmountTransition).not.toBeNull();

    unmount();

    await expect(unmountTransition).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('aborts workspace validation without detached scope changes on unmount', async () => {
    let resolveWorkspaceSelection: (principal: Principal) => void = () => undefined;
    const workspaceSelection = new Promise<Principal>((resolve) => {
      resolveWorkspaceSelection = resolve;
    });
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockReturnValueOnce(workspaceSelection);
    const { queryClient, unmount } = renderProvider();
    queryClient.setQueryData(['runs', sandboxId], ['old workspace data']);
    await screen.findByText('Development Sandbox');

    fireEvent.click(screen.getByRole('button', { name: 'Start unmount transition' }));
    await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(2));
    const validationSignal = vi.mocked(authAPI.me).mock.calls[1]?.[1]?.signal;
    expect(validationSignal?.aborted).toBe(false);

    unmount();
    expect(validationSignal?.aborted).toBe(true);
    await act(async () => {
      resolveWorkspaceSelection(adminPrincipal(companyId));
    });

    await expect(unmountTransition).rejects.toMatchObject({ name: 'AbortError' });
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    expect(queryClient.getQueryData(['runs', sandboxId])).toEqual(['old workspace data']);
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(localStorage.setItem).not.toHaveBeenCalledWith(
      `fermplot.workspace.${principalId}`,
      companyId
    );
  });

  it('rolls back persona validation without detached scope changes on unmount', async () => {
    let resolvePersonaSelection: (principal: Principal) => void = () => undefined;
    const personaSelection = new Promise<Principal>((resolve) => {
      resolvePersonaSelection = resolve;
    });
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(sandboxId))
      .mockReturnValueOnce(personaSelection);
    const { queryClient, unmount } = renderProvider();
    queryClient.setQueryData(['runs', sandboxId], ['old workspace data']);
    await screen.findByText('Development Sandbox');

    fireEvent.click(screen.getByRole('button', { name: 'Start persona unmount transition' }));
    await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(2));
    expect(document.cookie).toContain('fermplot_dev_persona=company-scientist');
    const validationSignal = vi.mocked(authAPI.me).mock.calls[1]?.[1]?.signal;

    unmount();
    expect(validationSignal?.aborted).toBe(true);
    await act(async () => {
      resolvePersonaSelection(companyScientistPrincipal());
    });

    await expect(personaUnmountTransition).rejects.toMatchObject({ name: 'AbortError' });
    expect(document.cookie).toContain('fermplot_dev_persona=workspace-administrator');
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    expect(queryClient.getQueryData(['runs', sandboxId])).toEqual(['old workspace data']);
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(localStorage.setItem).not.toHaveBeenCalledWith(
      `fermplot.workspace.${principalId}`,
      companyId
    );
  });
});
