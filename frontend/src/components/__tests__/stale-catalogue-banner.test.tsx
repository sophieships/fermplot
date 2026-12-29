import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { currentCatalogue } from '@/__tests__/app-api';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { createTestQueryClient, testQueryWrapper } from '@/__tests__/query-client';
import { StaleCatalogueBanner } from '../stale-catalogue-banner';

const WORKSPACE_ID = '7b0c1d2e-3f40-4a5b-8c6d-7e8f90a1b2c3';

let api: ApiFetchStub;

function renderBanner({ client = createTestQueryClient(), isSwitching = false } = {}) {
  return render(<StaleCatalogueBanner />, {
    wrapper: testQueryWrapper(client, { workspaceId: WORKSPACE_ID, isSwitching }),
  });
}

describe('StaleCatalogueBanner', () => {
  beforeEach(() => {
    api = stubApiFetch();
    api.on('get', '/api/catalogue-status', currentCatalogue);
  });

  it('reports a stale catalogue with the repair link once the workspace status arrives', async () => {
    api.on('get', '/api/catalogue-status', { ...currentCatalogue, stale: true });
    renderBanner();
    expect(
      await screen.findByRole('status', { name: 'Observations withheld: metric catalog changed' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Review and repair/ })).toHaveAttribute(
      'href',
      'https://github.com/sophieships/fermplot/blob/main/docs/ops/scientific-readiness.md#reviewed-apply-and-optional-repair'
    );
    const { headers } = api.lastRequest('get', '/api/catalogue-status');
    expect(headers.get('X-Workspace-ID')).toBe(WORKSPACE_ID);
  });

  it('shows nothing when the workspace catalogue is current', async () => {
    const client = createTestQueryClient();
    renderBanner({ client });
    await vi.waitFor(() =>
      expect(
        client.getQueryState(['catalogue-status', 'person:workspace', WORKSPACE_ID])?.status
      ).toBe('success')
    );
    expect(screen.queryByRole('link', { name: /Review and repair/ })).not.toBeInTheDocument();
  });

  it('asks nothing and shows nothing while the workspace is switching', () => {
    renderBanner({ isSwitching: true });
    expect(api.requests).toEqual([]);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
