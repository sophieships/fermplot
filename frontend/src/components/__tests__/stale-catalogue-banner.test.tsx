import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createTestQueryClient } from '@/__tests__/query-client';
import { catalogueStatusAPI } from '@/lib/api/endpoints/catalogue-status';
import { useCurrentUser } from '@/providers/auth-provider';
import { StaleCatalogueBanner } from '../stale-catalogue-banner';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: vi.fn(),
}));

vi.mock('@/lib/api/endpoints/catalogue-status', () => ({
  catalogueStatusAPI: { get: vi.fn() },
}));

const WORKSPACE_ID = '7b0c1d2e-3f40-4a5b-8c6d-7e8f90a1b2c3';

function currentUser(overrides: Record<string, unknown> = {}) {
  return {
    principal: { active_workspace: { id: WORKSPACE_ID } },
    isLoading: false,
    isSwitching: false,
    isAuthenticated: true,
    isWorkspaceReady: true,
    scopeKey: 'principal:workspace-a',
    error: null,
    ...overrides,
  };
}

function renderBanner(client = createTestQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <StaleCatalogueBanner />
    </QueryClientProvider>
  );
}

describe('StaleCatalogueBanner', () => {
  beforeEach(() => {
    vi.mocked(useCurrentUser).mockReturnValue(currentUser() as never);
  });

  afterEach(() => vi.clearAllMocks());

  it('reports a stale catalogue with the repair link once the workspace status arrives', async () => {
    vi.mocked(catalogueStatusAPI.get).mockResolvedValue({ stale: true });
    renderBanner();
    expect(
      await screen.findByRole('status', { name: 'Observations withheld: metric catalogue changed' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Review and repair/ })).toHaveAttribute(
      'href',
      'https://github.com/sophieships/fermplot-redesign/blob/main/docs/ops/scientific-readiness.md#reviewed-apply-and-optional-repair'
    );
    expect(catalogueStatusAPI.get).toHaveBeenCalledWith(
      expect.objectContaining({ workspaceId: WORKSPACE_ID })
    );
  });

  it('shows nothing when the workspace catalogue is current', async () => {
    vi.mocked(catalogueStatusAPI.get).mockResolvedValue({ stale: false });
    const client = createTestQueryClient();
    renderBanner(client);
    await vi.waitFor(() =>
      expect(
        client.getQueryState(['catalogue-status', 'principal:workspace-a', WORKSPACE_ID])?.status
      ).toBe('success')
    );
    expect(screen.queryByRole('link', { name: /Review and repair/ })).not.toBeInTheDocument();
  });

  it('asks nothing and shows nothing while the workspace is switching', () => {
    vi.mocked(useCurrentUser).mockReturnValue(currentUser({ isSwitching: true }) as never);
    renderBanner();
    expect(catalogueStatusAPI.get).not.toHaveBeenCalled();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
