import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AnalyticsSummary } from '@/features/analytics/components/analytics-summary';
import { RunStatus } from '@/features/runs/types';
import type { AnalysisRunListItem } from '@/lib/validation/analysis.schema';
import type {
  RunFacetField,
  RunFacets,
  RunFacetsResponse,
  RunSummary,
} from '@/lib/validation/runs.schema';

// The sections AnalyticsView renders. Since #472 it is only ever the workspace summary: the
// `?file=` analysis branch is gone, and a legacy `?file=` link additionally gets a notice from
// the page pointing at the run it belongs to.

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

/** The KPI card carrying `title`, so a number is asserted against the card that owns it. */
function kpiCard(title: string): HTMLElement {
  const card = screen.getByText(title).closest('a');
  if (!card) throw new Error(`No link wraps the "${title}" card`);
  return card;
}

afterEach(() => {
  onlineManager.setOnline(true);
});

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

    await screen.findByText('42');
    expect(within(kpiCard('Runs in workspace')).getByText('42')).toBeInTheDocument();
    expect(within(kpiCard('Completed runs')).getByText('17')).toBeInTheDocument();
    expect(within(kpiCard('Ingestions, last 7 days')).getByText('5')).toBeInTheDocument();
    // The KPI and the breakdown read one shared cache entry, so only the unfiltered call
    // and the completed-runs call reach the API.
    expect(getFacets).toHaveBeenCalledTimes(2);
  });

  it('lists each analysis run with its run link, method version and warning count', async () => {
    listAnalyses.mockResolvedValue({
      analysis_runs: [
        analysis({
          warnings: [
            { code: 'unit_mismatch', message: 'Units differ.' },
            { code: 'missing_phase', message: 'No phase context.' },
          ],
        }),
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
    expect(within(named).getByText('growth_rate')).toBeInTheDocument();
    expect(within(named).getByText('growth_rate.v2')).toBeInTheDocument();
    expect(within(named).getByText('completed')).toBeInTheDocument();
    expect(within(named).getByText('2')).toBeInTheDocument();
    // The rendered timestamp is locale- and zone-dependent; the machine-readable one is not.
    expect(within(named).getByText(/2026/).closest('time')).toHaveAttribute(
      'dateTime',
      '2026-08-10T09:00:00Z'
    );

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

  it('names an analysis with no run rather than inventing a link', async () => {
    listAnalyses.mockResolvedValue({
      analysis_runs: [analysis({ run_id: null })],
      total: 1,
      limit: 20,
      offset: 0,
      has_more: false,
    });
    renderSummary();

    const row = (await screen.findByText('Not linked to a run')).closest('tr');
    if (!row) throw new Error('The analysis row is not a table row');
    expect(within(row).queryByRole('link')).not.toBeInTheDocument();
  });

  it('draws one facet bar per bucket, each scaled within its own facet', async () => {
    const { container } = renderSummary();

    expect(await screen.findByText('Upstream')).toBeInTheDocument();
    expect(screen.getByText('Basel')).toBeInTheDocument();
    expect(screen.getByText('mAb-1')).toBeInTheDocument();

    await waitFor(() => {
      const bars = container.querySelectorAll<HTMLElement>('[data-testid="facet-bar"]');
      // Site and product lead their own facets at 100% even though 25 and 20 are below
      // the program leader's 30 — the facets are read column by column.
      expect([...bars].map((bar) => bar.style.width)).toEqual(['100%', '40%', '100%', '100%']);
    });
  });

  it('offers a way to compare runs', async () => {
    renderSummary();

    expect(await screen.findByRole('link', { name: /Compare runs/ })).toHaveAttribute(
      'href',
      '/analytics/compare'
    );
  });

  it('scales the bars off the largest bucket even when they arrive out of order', async () => {
    getFacets.mockResolvedValue(
      facetsResponse(
        {
          program: {
            buckets: [
              { value: 'Downstream', count: 12 },
              { value: 'Upstream', count: 30 },
            ],
            missing_count: 0,
          },
        },
        42
      )
    );
    const { container } = renderSummary();

    await screen.findByText('Downstream');
    await waitFor(() => {
      const bars = container.querySelectorAll<HTMLElement>('[data-testid="facet-bar"]');
      expect([...bars].map((bar) => bar.style.width)).toEqual(['40%', '100%']);
    });
  });

  it('reports a failed analyses list instead of claiming the workspace is empty', async () => {
    listAnalyses.mockRejectedValue(new Error('Analyses unreachable'));
    renderSummary();

    expect(await screen.findByText('Recent analyses could not load.')).toBeInTheDocument();
    expect(screen.getByText('Analyses unreachable')).toBeInTheDocument();
    expect(screen.queryByText(/No analyses in this workspace yet/)).not.toBeInTheDocument();

    listAnalyses.mockClear();
    await userEvent.click(screen.getAllByRole('button', { name: 'Try again' })[0]);
    expect(listAnalyses).toHaveBeenCalled();
  });

  it('falls back to run ids and says so when the run list fails, then recovers on retry', async () => {
    listRuns.mockRejectedValueOnce(new Error('Runs unreachable'));
    renderSummary();

    expect(await screen.findByRole('link', { name: 'run-1' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    expect(screen.getByText(/Run names could not load/)).toBeInTheDocument();
    expect(screen.queryByText('Recent analyses could not load.')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Fermentation 12')).toBeInTheDocument();
    expect(screen.queryByText(/Run names could not load/)).not.toBeInTheDocument();
  });

  it('offers a retry rather than an empty breakdown when facets fail', async () => {
    getFacets.mockRejectedValue(new Error('Facets unreachable'));
    renderSummary();

    expect(await screen.findByText('Run breakdown could not load.')).toBeInTheDocument();
    expect(screen.queryByText('No program recorded')).not.toBeInTheDocument();

    getFacets.mockClear();
    await userEvent.click(
      within(
        screen.getByText('Run breakdown could not load.').closest('div') as HTMLElement
      ).getByRole('button', { name: 'Try again' })
    );
    expect(getFacets).toHaveBeenCalled();
  });

  it('shows placeholders, not an empty workspace, while queries are paused offline', async () => {
    onlineManager.setOnline(false);
    const { container } = renderSummary();

    await waitFor(() => {
      expect(container.querySelectorAll('[data-slot="skeleton"]').length).toBeGreaterThan(0);
    });
    expect(screen.queryByText(/No analyses in this workspace yet/)).not.toBeInTheDocument();
    expect(screen.queryByText('No program recorded')).not.toBeInTheDocument();
  });
});
