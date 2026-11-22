import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { vi } from 'vitest';
import { navigation } from '@/__tests__/navigation-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { apiClient } from '@/lib/api/client';
import { authAPI } from '@/lib/api/endpoints/auth';
import type { Principal } from '@/lib/validation/auth.schema';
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

export function pendingUntilAborted(): typeof authAPI.me {
  return (_workspaceId, config) =>
    new Promise((_resolve, reject) => {
      config?.signal?.addEventListener('abort', () => reject(config.signal?.reason));
    });
}

export function Probe(): React.ReactElement {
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

export function renderProvider() {
  const queryClient = createTestQueryClient();
  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <Probe />
      </AuthProvider>
    </QueryClientProvider>
  );
  return { queryClient };
}

export const text = (testId: string) => screen.getByTestId(testId).textContent;

export async function flush(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

export function resetAuthHarness(): void {
  vi.clearAllMocks();
  vi.mocked(authAPI.me).mockReset();
  vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'jwt');
  navigation.pathname = '/';
  vi.mocked(localStorage.getItem).mockReturnValue(null);
  apiClient.setActiveWorkspace(null);
  // biome-ignore lint/suspicious/noDocumentCookie: reset the dev-only session selector between tests.
  document.cookie = 'fermplot_dev_persona=; Max-Age=0; Path=/';
}

export function cleanUpAuthHarness(): void {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  cleanup();
}
