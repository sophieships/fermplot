import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferredReply } from '@/__tests__/fetch-stub';
import { type AppRouter, renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { apiClient } from '@/lib/api/client';
import type { Principal } from '@/lib/api/endpoints/auth';
import { setAuthMode } from '@/lib/auth-mode';
import { AuthProvider, useCurrentUser } from '../auth-provider';
import {
  answerMe,
  askedWorkspaces,
  cleanUpAuthHarness,
  failure,
  meRequests,
  noAnswer,
  rememberWorkspace,
  resetAuthHarness,
  unreachable,
} from './auth-provider-harness';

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
    demo: false,
    example_workspace_id: null,
    context_required: false,
  };
}

function AuthProbe(): React.ReactElement {
  const {
    error,
    isLoading,
    isSwitching,
    principal,
    retry,
    selectDevPersona,
    selectWorkspace,
    signIn,
  } = useCurrentUser();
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
      <button type="button" onClick={() => signIn(adminPrincipal(sandboxId))}>
        Sign in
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

async function renderProvider(url = '/analytics/compare') {
  const queryClient = createTestQueryClient();
  const { router, unmount } = await renderAt(
    url,
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    </QueryClientProvider>,
    { route: '__root__' }
  );
  return { queryClient, router, unmount };
}

function holdNavigation(router: AppRouter) {
  const targets: string[] = [];
  let resume: (blocked: boolean) => void = () => undefined;
  const held = new Promise<boolean>((resolve) => {
    resume = resolve;
  });
  router.history.block({
    blockerFn: ({ nextLocation }) => {
      targets.push(nextLocation.href);
      return held;
    },
    enableBeforeUnload: false,
  });
  return {
    targets,
    release: () =>
      act(async () => {
        resume(false);
        await held;
      }),
  };
}

describe('AuthProvider workspace resolution', () => {
  beforeEach(() => {
    resetAuthHarness();
    setAuthMode('disabled');
    overlappingTransitions = null;
    unmountTransition = null;
    personaUnmountTransition = null;
  });

  afterEach(cleanUpAuthHarness);

  it('activates a remembered workspace with one request', async () => {
    rememberWorkspace(principalId, companyId);
    answerMe(adminPrincipal(companyId));

    await renderProvider();

    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(meRequests()).toHaveLength(1);
    expect(askedWorkspaces()[0]).toBe(companyId);
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
  });

  it('discards a remembered workspace the server no longer accepts', async () => {
    const staleWorkspaceId = '00000000-0000-0000-0000-000000000199';
    rememberWorkspace(principalId, staleWorkspaceId);
    answerMe(failure(404, 'Not Found'), adminPrincipal(null));

    await renderProvider();

    expect(await screen.findByText('choose')).toBeInTheDocument();
    expect(askedWorkspaces()[1]).toBe(null);
    expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${principalId}`);
    expect(localStorage.removeItem).toHaveBeenCalledWith('fermplot.workspace.last-principal');
    expect(apiClient.getActiveWorkspace()).toBeNull();
  });

  it('discards a remembered workspace the server answers for a different principal', async () => {
    rememberWorkspace(principalId, companyId);
    answerMe(companyScientistPrincipal(), adminPrincipal(null));

    await renderProvider();

    expect(await screen.findByText('choose')).toBeInTheDocument();
    expect(meRequests()).toHaveLength(2);
    expect(localStorage.removeItem).toHaveBeenCalledWith('fermplot.workspace.last-principal');
    expect(localStorage.removeItem).not.toHaveBeenCalledWith(`fermplot.workspace.${principalId}`);
  });

  it('persists a selection only after the server returns the matching context', async () => {
    answerMe(adminPrincipal(null), adminPrincipal(companyId));
    const user = userEvent.setup();
    const { queryClient, router } = await renderProvider('/analytics/compare?runs=old-run');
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
    expect(router.state.location.href).toBe('/analytics/compare');
    expect(router.history.length).toBe(1);
  });

  it('switches workspaces after signing in during a retried identity load', async () => {
    answerMe(unreachable, noAnswer, adminPrincipal(companyId));
    const user = userEvent.setup();
    await renderProvider();
    await screen.findByText('Network request failed');

    await user.click(screen.getByRole('button', { name: 'Retry identity' }));
    await waitFor(() => expect(meRequests()).toHaveLength(2));
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    await screen.findByText('Development Sandbox');

    await user.click(screen.getByRole('button', { name: 'Select company' }));

    await screen.findByText('Fictional Company History');
    expect(askedWorkspaces().at(-1)).toBe(companyId);
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
  });

  it('re-resolves and isolates state after selecting a development persona', async () => {
    answerMe(adminPrincipal(sandboxId), companyScientistPrincipal());
    const user = userEvent.setup();
    const { queryClient } = await renderProvider();
    queryClient.setQueryData(['runs', sandboxId], ['old workspace data']);
    await screen.findByText('Development Sandbox');

    await user.click(screen.getByRole('button', { name: 'Select scientist' }));

    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(askedWorkspaces()[1]).toBe(null);
    expect(document.cookie).toContain('fermplot_dev_persona=company-scientist');
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
    expect(queryClient.getQueryData(['runs', sandboxId])).toBeUndefined();
  });

  it.each([
    ['/runs/old-workspace-run', '/runs'],
    ['/artifacts/old-workspace-artifact', '/artifacts'],
    ['/experiments/old-workspace-experiment/imports', '/experiments'],
  ])('keeps the old scope blocked until %s reaches %s', async (pathname, listRoute) => {
    answerMe(adminPrincipal(sandboxId), adminPrincipal(companyId));
    const user = userEvent.setup();
    const { router } = await renderProvider(pathname);
    await screen.findByText('Development Sandbox');
    const navigation = holdNavigation(router);

    await user.click(screen.getByRole('button', { name: 'Select company' }));

    await waitFor(() => expect(navigation.targets).toEqual([listRoute]));
    expect(screen.getByTestId('switching')).toHaveTextContent('switching');
    expect(screen.getByText('Development Sandbox')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    expect(localStorage.setItem).not.toHaveBeenCalledWith(
      `fermplot.workspace.${principalId}`,
      companyId
    );

    await navigation.release();

    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(screen.getByTestId('switching')).toHaveTextContent('idle');
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
    expect(router.state.location.href).toBe(listRoute);
  });

  it('clears run discovery filters before switching workspaces', async () => {
    answerMe(adminPrincipal(sandboxId), adminPrincipal(companyId));
    const user = userEvent.setup();
    const { router } = await renderProvider(
      '/runs?program=Legacy+Program&site=Old+Site&model_key=old-model&tag=company-only'
    );
    await screen.findByText('Development Sandbox');

    await user.click(screen.getByRole('button', { name: 'Select company' }));

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(1);
  });

  it('rolls back a persona when safe navigation times out', async () => {
    answerMe(adminPrincipal(sandboxId), companyScientistPrincipal(), adminPrincipal(sandboxId));
    const { router } = await renderProvider('/runs/old-workspace-run');
    await screen.findByText('Development Sandbox');
    const navigation = holdNavigation(router);
    vi.useFakeTimers();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Select scientist' }));
      await vi.waitFor(() => expect(navigation.targets).toEqual(['/runs']));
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

  it('settles overlapping selections and lets only the first transition activate', async () => {
    const workspaceSelection = deferredReply<Principal>();
    answerMe(adminPrincipal(sandboxId), workspaceSelection.promise);
    await renderProvider();
    await screen.findByText('Development Sandbox');

    fireEvent.click(screen.getByRole('button', { name: 'Start overlapping transitions' }));

    await waitFor(() => expect(meRequests()).toHaveLength(2));
    expect(document.cookie).not.toContain('fermplot_dev_persona=company-scientist');
    expect(apiClient.getActiveWorkspace()).toBe(sandboxId);

    await act(async () => {
      workspaceSelection.resolve(adminPrincipal(companyId));
      await overlappingTransitions;
    });

    expect(overlappingTransitions).not.toBeNull();
    await expect(overlappingTransitions).resolves.toEqual([
      expect.objectContaining({ status: 'fulfilled' }),
      expect.objectContaining({ status: 'fulfilled' }),
    ]);
    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
    expect(meRequests()).toHaveLength(2);
  });

  it('rejects a pending transition when the provider unmounts', async () => {
    answerMe(adminPrincipal(sandboxId), adminPrincipal(companyId));
    const { router, unmount } = await renderProvider('/runs/old-workspace-run');
    await screen.findByText('Development Sandbox');
    const navigation = holdNavigation(router);

    fireEvent.click(screen.getByRole('button', { name: 'Start unmount transition' }));
    await waitFor(() => expect(navigation.targets).toEqual(['/runs']));
    expect(unmountTransition).not.toBeNull();

    unmount();

    await expect(unmountTransition).rejects.toMatchObject({ name: 'AbortError' });
  });
});
