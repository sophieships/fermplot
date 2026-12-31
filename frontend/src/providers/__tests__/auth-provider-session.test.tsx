import { QueryClientProvider } from '@tanstack/react-query';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredBody } from '@/__tests__/fetch-stub';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { withTabStorage } from '@/__tests__/session-storage';
import { toast } from '@/__tests__/toast-mock';
import { apiClient } from '@/lib/api/client';
import type { Principal } from '@/lib/api/endpoints/auth';
import { setAuthMode } from '@/lib/auth-mode';
import { AuthProvider, useCurrentUser } from '../auth-provider';
import {
  answerMe,
  cleanUpAuthHarness,
  failure,
  flush,
  meRequests,
  resetAuthHarness,
  signedOut,
} from './auth-provider-harness';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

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
    demo: false,
    example_workspace_id: null,
    context_required: false,
  };
}

let api: ApiFetchStub;
let signInPrincipal: Principal;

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
      <button type="button" onClick={() => signIn(signInPrincipal)}>
        Seed
      </button>
      <button type="button" onClick={() => void signOut()}>
        Sign out
      </button>
    </div>
  );
}

async function renderProvider(url = '/runs') {
  const queryClient = createTestQueryClient();
  queryClient.setQueryData(['runs'], [{ id: 'cached' }]);
  const { router } = await renderAt(
    url,
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <Probe />
      </AuthProvider>
    </QueryClientProvider>,
    { route: '__root__' }
  );
  return { queryClient, router };
}

describe('AuthProvider sessions', () => {
  beforeEach(() => {
    api = resetAuthHarness();
    signInPrincipal = principal();
  });

  afterEach(cleanUpAuthHarness);

  it('seeds the principal from signIn without another /auth/me call', async () => {
    answerMe(signedOut());
    await renderProvider('/login');
    expect(await screen.findByText('anonymous')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Seed' }));

    expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();
    expect(meRequests()).toHaveLength(1);
    expect(apiClient.getActiveWorkspace()).toBe(workspace.id);
  });

  it('keeps its own entries and removes another sign-in’s when a session loads', async () => {
    const own = `fermplot.signed-in.${principal().id}:${workspace.id}.command.things.make.t1`;
    const tab = new Map([
      [own, '{"key":"a"}'],
      ['fermplot.signed-in.alice:ws-1.command.things.make.t1', '{"key":"b"}'],
      ['other-tab-state', '1'],
    ]);
    answerMe(principal());

    await withTabStorage(tab, async () => {
      await renderProvider();
      expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();
    });

    expect(tab.has(own)).toBe(true);
    expect(tab.has('other-tab-state')).toBe(true);
    expect(tab.has('fermplot.signed-in.alice:ws-1.command.things.make.t1')).toBe(false);
  });

  it('removes every signed-in entry from the tab when the identity load finds no session', async () => {
    const tab = new Map([
      ['fermplot.signed-in.alice:ws-1.command.things.make.t1', '{"key":"b"}'],
      ['other-tab-state', '1'],
    ]);
    answerMe(signedOut());

    await withTabStorage(tab, async () => {
      await renderProvider('/login');
      expect(await screen.findByText('anonymous')).toBeInTheDocument();
    });

    expect([...tab.keys()]).toEqual(['other-tab-state']);
  });

  const demoWorkspace = {
    id: '00000000-0000-0000-0000-000000000101',
    slug: 'examples',
    name: 'Examples',
    role: 'viewer',
  };

  function firstRunPrincipal(): Principal {
    return {
      ...principal(),
      workspaces: [demoWorkspace, workspace],
      active_workspace: null,
      context_required: true,
      example_workspace_id: demoWorkspace.id,
    };
  }

  it('opens the owned workspace after invite acceptance and a later sign-in', async () => {
    answerMe(signedOut());
    api.on('post', '/api/auth/logout', new Response(null, { status: 204 }));
    signInPrincipal = firstRunPrincipal();
    await renderProvider();
    await screen.findByText('anonymous');

    for (let attempt = 0; attempt < 2; attempt += 1) {
      await userEvent.click(screen.getByRole('button', { name: 'Seed' }));
      await screen.findByText('signed in as Ada');
      expect(apiClient.getActiveWorkspace()).toBe(workspace.id);
      expect(localStorage.setItem).toHaveBeenCalledWith(
        `fermplot.workspace.${principal().id}`,
        workspace.id
      );
      await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
      await screen.findByText('anonymous');
      expect(apiClient.getActiveWorkspace()).toBeNull();
    }
  });

  it('selects the owned workspace when loading a session without a stored choice', async () => {
    answerMe(firstRunPrincipal());
    await renderProvider();
    await screen.findByText('signed in as Ada');
    expect(apiClient.getActiveWorkspace()).toBe(workspace.id);
  });

  it('selects the demo workspace for a demo session without a stored choice', async () => {
    answerMe({ ...firstRunPrincipal(), demo: true });
    await renderProvider();
    await screen.findByText('signed in as Ada');
    expect(apiClient.getActiveWorkspace()).toBe(demoWorkspace.id);
  });

  it.each([
    [
      'a selected demo',
      { active_workspace: demoWorkspace, context_required: false },
      demoWorkspace.id,
    ],
    [
      'ambiguous owned workspaces',
      {
        workspaces: [
          workspace,
          demoWorkspace,
          { ...workspace, id: '00000000-0000-0000-0000-000000000102' },
        ],
      },
      null,
    ],
    ['no example membership', { example_workspace_id: null }, null],
    [
      'a non-admin membership',
      { workspaces: [demoWorkspace, { ...workspace, role: 'viewer' }] },
      null,
    ],
  ] satisfies [string, Partial<Principal>, string | null][])(
    'preserves %s',
    async (_label, overrides, expected) => {
      answerMe({ ...firstRunPrincipal(), ...overrides });
      await renderProvider();
      await screen.findByText('signed in as Ada');
      expect(apiClient.getActiveWorkspace()).toBe(expected);
    }
  );

  it('signs out: logout, cache cleared, workspace forgotten, /login', async () => {
    answerMe(principal());
    api.on('post', '/api/auth/logout', new Response(null, { status: 204 }));
    const { queryClient, router } = await renderProvider();
    expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    await waitFor(() => expect(screen.getByText('anonymous')).toBeInTheDocument());
    expect(api.requestsTo('post', '/api/auth/logout')).toHaveLength(1);
    expect(queryClient.getQueryData(['runs'])).toBeUndefined();
    expect(apiClient.getActiveWorkspace()).toBeNull();
    expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${principal().id}`);
    await waitFor(() => expect(router.state.location.href).toBe('/login'));
    expect(router.history.length).toBe(1);
  });

  it('removes the search and compare recents on sign-out, so the next user never sees them', async () => {
    const recentKeys = [
      'fermplot.signed-in.user-1:ws-1.palette.recent',
      'fermplot.signed-in.user-1:ws-1.compare.recent-cohorts',
    ];
    Object.defineProperty(localStorage, 'length', { value: 2, configurable: true });
    Object.defineProperty(localStorage, 'key', {
      value: (index: number) => recentKeys[index] ?? null,
      configurable: true,
    });
    try {
      answerMe(principal());
      api.on('post', '/api/auth/logout', new Response(null, { status: 204 }));
      await renderProvider();
      expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));

      await waitFor(() => expect(screen.getByText('anonymous')).toBeInTheDocument());
      expect(localStorage.removeItem).toHaveBeenCalledWith(
        'fermplot.signed-in.user-1:ws-1.palette.recent'
      );
      expect(localStorage.removeItem).toHaveBeenCalledWith(
        'fermplot.signed-in.user-1:ws-1.compare.recent-cohorts'
      );
    } finally {
      Reflect.deleteProperty(localStorage, 'length');
      Reflect.deleteProperty(localStorage, 'key');
    }
  });

  it('keeps the session and says so when logout fails', async () => {
    answerMe(principal());
    api.on('post', '/api/auth/logout', failure(503, 'Unavailable'));
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const { queryClient, router } = await renderProvider();
    expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(expect.stringMatching(/couldn't sign out/i))
    );
    expect(screen.getByText('signed in as Ada')).toBeInTheDocument();
    expect(queryClient.getQueryData(['runs'])).toEqual([{ id: 'cached' }]);
    expect(apiClient.getActiveWorkspace()).toBe(workspace.id);
    expect(router.state.location.href).toBe('/runs');
  });

  it('drops a late identity-load rejection that lands after signIn', async () => {
    const load = deferredBody<{ detail: string }>();
    const { body, headers } = load.response;
    answerMe(new Response(body, { status: 401, headers }));
    const { router } = await renderProvider('/runs');
    expect(await screen.findByText('loading')).toBeInTheDocument();
    await flush();

    await userEvent.click(screen.getByRole('button', { name: 'Seed' }));
    expect(await screen.findByText('signed in as Ada')).toBeInTheDocument();

    expect(meRequests()[0].signal?.aborted).toBe(true);
    load.resolve({ detail: 'Missing session token' });
    await flush();

    expect(screen.getByText('signed in as Ada')).toBeInTheDocument();
    expect(router.state.location.href).toBe('/runs');
  });

  it('routes a 401 on a workspace route to /login under jwt mode', async () => {
    answerMe(signedOut());

    const { router } = await renderProvider('/runs?tab=data');

    await waitFor(() =>
      expect(router.state.location.href).toBe('/login?next=%2Fruns%3Ftab%3Ddata')
    );
    expect(router.history.length).toBe(1);
  });

  it('leaves the quiet unauthenticated state outside jwt mode', async () => {
    setAuthMode('disabled');
    answerMe(signedOut());

    const { router } = await renderProvider();

    expect(await screen.findByText('anonymous')).toBeInTheDocument();
    expect(router.state.location.href).toBe('/runs');
  });
});
