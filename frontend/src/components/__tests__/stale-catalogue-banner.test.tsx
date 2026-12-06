import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createTestQueryClient } from '@/__tests__/query-client';
import { catalogueStatusAPI } from '@/lib/api/endpoints/catalogue-status';
import { StaleCatalogueBanner } from '../stale-catalogue-banner';

const auth = vi.hoisted(() => ({ isSwitching: false }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => currentUser(),
}));

vi.mock('@/lib/api/endpoints/catalogue-status', () => ({
  catalogueStatusAPI: { get: vi.fn() },
}));

const WORKSPACE_ID = '7b0c1d2e-3f40-4a5b-8c6d-7e8f90a1b2c3';
const catalogueStatus = {
  stale: false,
  pilot_plan: 'current',
  recompute: {
    status: 'sweeping',
    generation: null,
    pending_experiments: 0,
    pending_cells: 0,
    failed_cells: 0,
    blocked_reason: null,
  },
} as const;

function currentUser() {
  return {
    principal: { active_workspace: { id: WORKSPACE_ID } },
    isLoading: false,
    isSwitching: auth.isSwitching,
    isAuthenticated: true,
    isWorkspaceReady: true,
    scopeKey: 'principal:workspace-a',
    error: null,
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
    auth.isSwitching = false;
  });

  afterEach(() => vi.clearAllMocks());

  it('reports a stale catalogue with the repair link once the workspace status arrives', async () => {
    vi.mocked(catalogueStatusAPI.get).mockResolvedValue({ ...catalogueStatus, stale: true });
    renderBanner();
    expect(
      await screen.findByRole('status', { name: 'Observations withheld: metric catalog changed' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Review and repair/ })).toHaveAttribute(
      'href',
      'https://github.com/sophieships/fermplot/blob/main/docs/ops/scientific-readiness.md#reviewed-apply-and-optional-repair'
    );
    expect(catalogueStatusAPI.get).toHaveBeenCalledWith(
      expect.objectContaining({ workspaceId: WORKSPACE_ID })
    );
  });

  it('shows nothing when the workspace catalogue is current', async () => {
    vi.mocked(catalogueStatusAPI.get).mockResolvedValue(catalogueStatus);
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
    auth.isSwitching = true;
    renderBanner();
    expect(catalogueStatusAPI.get).not.toHaveBeenCalled();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
