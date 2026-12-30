import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, screen } from '@testing-library/react';
import { type ReactNode, useState } from 'react';
import { vi } from 'vitest';
import { type ApiFetchStub, inTurn, type Reply, stubApiFetch } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { apiClient } from '@/lib/api/client';
import type { Principal } from '@/lib/api/endpoints/auth';
import { setAuthMode } from '@/lib/auth-mode';
import { AuthProvider, useCurrentUser } from '../auth-provider';

export const adminId = '00000000-0000-0000-0000-000000000202';
export const scientistId = '00000000-0000-0000-0000-000000000201';
export const outsiderId = '00000000-0000-0000-0000-000000000299';
export const sandboxId = '00000000-0000-0000-0000-000000000100';
export const companyId = '00000000-0000-0000-0000-000000000101';
export const sandbox = { id: sandboxId, slug: 'sandbox', name: 'Sandbox', role: 'admin' };
export const company = { id: companyId, slug: 'company', name: 'Company', role: 'admin' };

export function admin(overrides: Partial<Principal> = {}): Principal {
  return {
    id: adminId,
    display_name: 'Administrator',
    principal_type: 'user',
    roles: ['admin'],
    email: 'admin@example.com',
    platform_roles: [],
    workspaces: [sandbox, company],
    active_workspace: sandbox,
    demo: false,
    example_workspace_id: null,
    context_required: false,
    ...overrides,
  };
}

export function scientist(overrides: Partial<Principal> = {}): Principal {
  return admin({
    id: scientistId,
    display_name: 'Scientist',
    roles: [],
    workspaces: [{ ...company, role: 'scientist' }],
    active_workspace: { ...company, role: 'scientist' },
    ...overrides,
  });
}

export function rememberWorkspace(forPrincipalId: string, workspaceId: string): void {
  const entries: Record<string, string> = {
    'fermplot.workspace.last-principal': forPrincipalId,
    [`fermplot.workspace.${forPrincipalId}`]: workspaceId,
  };
  vi.mocked(localStorage.getItem).mockImplementation((key: string) => entries[key] ?? null);
}

let api: ApiFetchStub;

/** Answers each `GET /api/auth/me` in turn, then repeats the last answer. */
export function answerMe(...replies: [Reply<Principal>, ...Reply<Principal>[]]): void {
  api.on('get', '/api/auth/me', inTurn(...replies));
}

export const meRequests = () => api.requestsTo('get', '/api/auth/me');

/** The workspace each identity request named, in order; null where it named none. */
export const askedWorkspaces = () =>
  meRequests().map(({ headers }) => headers.get('X-Workspace-ID'));

export function failure(status: number, statusText: string, detail = statusText): Response {
  return jsonResponse({ detail }, { status, statusText });
}

/** The answer to a browser with no session cookie, which the client does not try to refresh. */
export const signedOut = () => failure(401, 'Unauthorized', 'Missing session token');

export const unreachable = () => Promise.reject(new TypeError('Failed to fetch'));

/** No answer until the request is aborted. */
export const noAnswer = () => new Promise<Response>(() => undefined);

function Probe(): React.ReactElement {
  const user = useCurrentUser();
  const [outcome, setOutcome] = useState('none');
  const settle = (action: Promise<void>) =>
    action.then(
      () => setOutcome('done'),
      (failure: Error) => setOutcome(failure.message)
    );
  return (
    <div>
      <p data-testid="workspace">
        {user.isLoading ? 'loading' : (user.principal?.active_workspace?.name ?? 'none')}
      </p>
      <p data-testid="name">{user.principal?.display_name ?? 'anonymous'}</p>
      <p data-testid="switching">{user.isSwitching ? 'switching' : 'idle'}</p>
      <p data-testid="error">{user.error?.message ?? 'no error'}</p>
      <p data-testid="scope">{user.scopeKey}</p>
      <p data-testid="persona">{user.activeDevPersona ?? 'no persona'}</p>
      <p data-testid="admin-role">{user.hasRole('admin') ? 'admin' : 'not admin'}</p>
      <p data-testid="outcome">{outcome}</p>
      <button type="button" onClick={() => void settle(user.selectWorkspace(companyId))}>
        Select company
      </button>
      <button type="button" onClick={() => void settle(user.selectDevPersona('company-scientist'))}>
        Select scientist
      </button>
      <button type="button" onClick={() => void settle(user.recoverLostWorkspace())}>
        Recover
      </button>
      <button type="button" onClick={() => void settle(user.signOut())}>
        Sign out
      </button>
      <button type="button" onClick={() => user.signIn(admin())}>
        Sign in
      </button>
      <button type="button" onClick={user.retry}>
        Retry
      </button>
    </div>
  );
}

export async function renderProvider({
  children = <Probe />,
  url = '/',
}: {
  children?: ReactNode;
  url?: string;
} = {}) {
  const queryClient = createTestQueryClient();
  const { router } = await renderAt(
    url,
    <QueryClientProvider client={queryClient}>
      <AuthProvider>{children}</AuthProvider>
    </QueryClientProvider>,
    { route: '__root__' }
  );
  return { queryClient, router };
}

export const text = (testId: string) => screen.getByTestId(testId).textContent;

export async function flush(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

/** Starts a jwt session test. Under `setAuthMode('disabled')` the development personas are on. */
export function resetAuthHarness(): ApiFetchStub {
  vi.clearAllMocks();
  api = stubApiFetch();
  vi.stubEnv('MODE', 'development');
  // A refused session sends the browser itself to sign-in, which would leave the test page.
  vi.spyOn(window.location, 'assign').mockImplementation(() => undefined);
  setAuthMode('jwt');
  vi.mocked(localStorage.getItem).mockReturnValue(null);
  apiClient.setActiveWorkspace(null);
  // Reset the dev-only session selector between tests.
  document.cookie = 'fermplot_dev_persona=; Max-Age=0; Path=/';
  return api;
}

export function cleanUpAuthHarness(): void {
  vi.useRealTimers();
  cleanup();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
}
