import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '@/lib/api/client';
import { authAPI } from '@/lib/api/endpoints/auth';
import type { Principal } from '@/lib/validation/auth.schema';
import { AuthProvider, useCurrentUser } from '../auth-provider';

vi.mock('@/lib/api/endpoints/auth', () => ({
  authAPI: {
    me: vi.fn(),
  },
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
    context_required: activeWorkspace === null,
  };
}

function AuthProbe(): React.ReactElement {
  const { isLoading, principal, selectWorkspace } = useCurrentUser();
  return (
    <div>
      <span>{isLoading ? 'loading' : (principal?.active_workspace?.name ?? 'choose')}</span>
      <button type="button" onClick={() => selectWorkspace(companyId)}>
        Select company
      </button>
    </div>
  );
}

function renderProvider(): void {
  render(
    <AuthProvider>
      <AuthProbe />
    </AuthProvider>
  );
}

describe('AuthProvider workspace resolution', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(localStorage.getItem).mockReturnValue(null);
    apiClient.setActiveWorkspace(null);
  });

  afterEach(() => cleanup());

  it('revalidates a remembered workspace before activating it', async () => {
    vi.mocked(localStorage.getItem).mockReturnValue(companyId);
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(null))
      .mockResolvedValueOnce(adminPrincipal(companyId));

    renderProvider();

    expect(await screen.findByText('Fictional Company History')).toBeInTheDocument();
    expect(authAPI.me).toHaveBeenNthCalledWith(
      1,
      null,
      expect.objectContaining({ retry: { times: 1 } })
    );
    expect(authAPI.me).toHaveBeenNthCalledWith(
      2,
      companyId,
      expect.objectContaining({ retry: { times: 1 } })
    );
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
  });

  it('discards a remembered workspace that is absent from current memberships', async () => {
    const staleWorkspaceId = '00000000-0000-0000-0000-000000000199';
    vi.mocked(localStorage.getItem).mockReturnValue(staleWorkspaceId);
    vi.mocked(authAPI.me).mockResolvedValueOnce(adminPrincipal(null));

    renderProvider();

    expect(await screen.findByText('choose')).toBeInTheDocument();
    expect(authAPI.me).toHaveBeenCalledTimes(1);
    expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${principalId}`);
    expect(apiClient.getActiveWorkspace()).toBeNull();
  });

  it('persists a selection only after the server returns the matching context', async () => {
    vi.mocked(authAPI.me)
      .mockResolvedValueOnce(adminPrincipal(null))
      .mockResolvedValueOnce(adminPrincipal(companyId));
    const user = userEvent.setup();
    renderProvider();
    await screen.findByText('choose');

    await user.click(screen.getByRole('button', { name: 'Select company' }));

    await waitFor(() => {
      expect(localStorage.setItem).toHaveBeenCalledWith(
        `fermplot.workspace.${principalId}`,
        companyId
      );
    });
    expect(apiClient.getActiveWorkspace()).toBe(companyId);
  });
});
