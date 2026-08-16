import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AnalyticsSummary } from '@/features/analytics/components/analytics-summary';
import { RunStatus } from '@/features/runs/types';
import type { AnalysisRunListItem } from '@/lib/validation/analysis.schema';
import type {
  RunFacetField,
  RunFacets,
  RunFacetsResponse,
  RunSummary,
} from '@/lib/validation/runs.schema';

// The sections AnalyticsView renders below its `?file=` branch. The server component holds
// no logic of its own beyond that branch, so the client summary is what there is to cover.

vi.mock('@/lib/api/endpoints/analysis', () => ({ analysisAPI: { list: vi.fn() } }));
vi.mock('@/lib/api/endpoints/ingestions', () => ({ ingestionsAPI: { list: vi.fn() } }));
vi.mock('@/lib/api/endpoints/runs', () => ({ runsAPI: { list: vi.fn(), facets: vi.fn() } }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

const { analysisAPI } = await import('@/lib/api/endpoints/analysis');
const { ingestionsAPI } = await import('@/lib/api/endpoints/ingestions');
const { runsAPI } = await import('@/lib/api/endpoints/runs');

const listAnalyses = vi.mocked(analysisAPI.list);
const listIngestions = vi.mocked(ingestionsAPI.list);
const listRuns = vi.mocked(runsAPI.list);
const getFacets = vi.mocked(runsAPI.facets);

const EMPTY_FACET: RunFacetField = { buckets: [], missing_count: 0 };

function facetsResponse(fields: Partial<RunFacets>, total: number): RunFacetsResponse {
  return {
    total,
    facets: {
      program: EMPTY_FACET,
      site: EMPTY_FACET,
      scale_l: EMPTY_FACET,
      organism: EMPTY_FACET,
      product: EMPTY_FACET,
      model_key: EMPTY_FACET,
      operation_mode: EMPTY_FACET,
      anomaly_profile: EMPTY_FACET,
      campaign: EMPTY_FACET,
      seed: EMPTY_FACET,
      tags: EMPTY_FACET,
      ...fields,
    },
  };
}

function run(id: string, name: string): RunSummary {
  return {
    id,
    name,
    status: RunStatus.COMPLETED,
    timezone: null,
    run_start_ts_utc: null,
    run_end_ts_utc: null,
    created_at: '2026-08-01T00:00:00Z',
    experiment_id: null,
    program: null,
    site: null,
    scale_l: null,
    organism: null,
    product: null,
    model_key: null,
    operation_mode: null,
    anomaly_profile: null,
    campaign: null,
    seed: null,
    tags: null,
  };
}

function analysis(overrides: Partial<AnalysisRunListItem> = {}): AnalysisRunListItem {
  return {
    id: 'analysis-1',
    run_id: 'run-1',
    analysis_type: 'growth_rate',
    method_version: 'growth_rate.v2',
    status: 'completed',
    warnings: null,
    created_at: '2026-08-10T09:00:00Z',
    created_by: null,
    ...overrides,
  };
}

function renderSummary(): RenderResult {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AnalyticsSummary />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  getFacets.mockImplementation((params) =>
    Promise.resolve(
      params?.status === 'completed'
        ? facetsResponse({}, 17)
        : facetsResponse(
            {
              program: {
                buckets: [
                  { value: 'Upstream', count: 30 },
                  { value: 'Downstream', count: 12 },
                ],
                missing_count: 0,
              },
              site: { buckets: [{ value: 'Basel', count: 25 }], missing_count: 17 },
              product: { buckets: [{ value: 'mAb-1', count: 20 }], missing_count: 22 },
            },
            42
          )
    )
  );
  listIngestions.mockResolvedValue({ jobs: [], total: 5, limit: 1, offset: 0, has_more: false });
  listRuns.mockResolvedValue({
    runs: [run('run-1', 'Fermentation 12')],
    total: 1,
    limit: 200,
    offset: 0,
  });
  listAnalyses.mockResolvedValue({
    analysis_runs: [analysis()],
    total: 1,
    limit: 20,
    offset: 0,
    has_more: false,
  });
});

describe('analytics summary', () => {
  it('reports the workspace KPIs the dashboard reports', async () => {
    renderSummary();

    expect(await screen.findByText('42')).toBeInTheDocument();
    expect(screen.getByText('17')).toBeInTheDocument();
    expect(screen.getByText('5')).toBeInTheDocument();
  });

  it('lists each analysis run with its run link, method version and warning count', async () => {
    listAnalyses.mockResolvedValue({
      analysis_runs: [
        analysis({ warnings: [{ code: 'unit_mismatch' }, { code: 'missing_phase' }] }),
        analysis({ id: 'analysis-2', run_id: 'run-unlisted', analysis_type: 'yield' }),
      ],
      total: 2,
      limit: 20,
      offset: 0,
      has_more: false,
    });
    renderSummary();

    const named = (await screen.findByText('Fermentation 12')).closest('tr');
    if (!named) throw new Error('The analysis row is not a table row');
    expect(within(named).getByRole('link')).toHaveAttribute('href', '/runs/run-1');
    expect(within(named).getByText('growth_rate.v2')).toBeInTheDocument();
    expect(within(named).getByText('2')).toBeInTheDocument();

    // A run outside the sampled page still links; only its label falls back to the id.
    expect(screen.getByRole('link', { name: 'run-unlisted' })).toHaveAttribute(
      'href',
      '/runs/run-unlisted'
    );
  });

  it('guides an empty workspace to its runs instead of showing sample rows', async () => {
    listAnalyses.mockResolvedValue({
      analysis_runs: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    });
    renderSummary();

    expect(
      await screen.findByText(/No analyses in this workspace yet/, { exact: false })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Browse runs' })).toHaveAttribute('href', '/runs');
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('draws one facet bar per bucket, scaled against the leading bucket', async () => {
    const { container } = renderSummary();

    expect(await screen.findByText('Upstream')).toBeInTheDocument();
    expect(screen.getByText('Basel')).toBeInTheDocument();
    expect(screen.getByText('mAb-1')).toBeInTheDocument();

    await waitFor(() => {
      // `li div` keeps the CTA button, which is also bg-primary, out of the count.
      const bars = container.querySelectorAll<HTMLElement>('li div.bg-primary');
      expect(bars).toHaveLength(4);
      expect(bars[0].style.width).toBe('100%');
      expect(bars[1].style.width).toBe('40%');
    });
  });

  it('offers a way to compare runs', async () => {
    renderSummary();

    expect(await screen.findByRole('link', { name: /Compare runs/ })).toHaveAttribute(
      'href',
      '/analytics/compare'
    );
  });
});
