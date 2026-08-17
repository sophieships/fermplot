import { waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { runsAPI } from '@/lib/api/endpoints/runs';
import RunsView from '../runs-view';
import { renderWithProviders } from './test-utils';

const mocks = vi.hoisted(() => ({ searchParams: new URLSearchParams() }));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { list: vi.fn(), facets: vi.fn() },
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/runs',
  useSearchParams: () => mocks.searchParams,
}));

const EMPTY_FACET_FIELD = { buckets: [], missing_count: 0 };
const EMPTY_FACETS_RESPONSE = {
  facets: {
    program: EMPTY_FACET_FIELD,
    site: EMPTY_FACET_FIELD,
    scale_l: EMPTY_FACET_FIELD,
    organism: EMPTY_FACET_FIELD,
    product: EMPTY_FACET_FIELD,
    model_key: EMPTY_FACET_FIELD,
    operation_mode: EMPTY_FACET_FIELD,
    anomaly_profile: EMPTY_FACET_FIELD,
    campaign: EMPTY_FACET_FIELD,
    seed: EMPTY_FACET_FIELD,
    tags: EMPTY_FACET_FIELD,
  },
  total: 0,
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [], total: 0, limit: 50, offset: 0 });
});

// The command palette's only lever on this view is the URL it lands on, so the params it
// writes have to survive all the way into the request.
describe('RunsView with palette filter params in the URL', () => {
  it('forwards organism, product, and campaign to the runs request', async () => {
    mocks.searchParams = new URLSearchParams('organism=E.+coli&product=mAb-1&campaign=C-7');

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ organism: 'E. coli', product: 'mAb-1', campaign: 'C-7' }),
        expect.anything()
      )
    );
  });
});
