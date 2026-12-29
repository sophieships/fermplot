import { onlineManager } from '@tanstack/react-query';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { renderApp } from '@/__tests__/test-app';
import { AnalyticsSummary } from '@/features/analytics/components/analytics-summary';
import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import type { RunFacets } from '@/lib/api/endpoints/runs';

let api: ReturnType<typeof stubApiFetch>;

function serveFacets(fields: Partial<RunFacets>) {
  api.on('get', '/api/runs/facets', ({ query }) =>
    query.get('status') === 'completed'
      ? { total: 17, facets: emptyRunFacets }
      : { total: 42, facets: { ...emptyRunFacets, ...fields } }
  );
}

function serveAnalyses(...analysis_runs: AnalysisRunListItem[]) {
  api.on('get', '/api/analysis-runs', {
    analysis_runs,
    total: analysis_runs.length,
    limit: 20,
    offset: 0,
    has_more: false,
  });
}

function analysis(overrides: Partial<AnalysisRunListItem> = {}): AnalysisRunListItem {
  return {
    id: 'analysis-1',
    run_id: 'run-1',
    analysis_type: 'growth_rate',
    method_version: 'growth_rate.v2',
    quality_filter: null,
    input_query: null,
    parameters: null,
    study_response: null,
    older_execution_count: 0,
    results: [],
    status: 'completed',
    warnings: null,
    created_at: '2026-08-10T09:00:00Z',
    created_by: null,
    ...overrides,
  };
}

const renderSummary = () => renderApp(<AnalyticsSummary />);

function kpiCard(title: string): HTMLElement {
  const card = screen.getByText(title).closest('a');
  if (!card) throw new Error(`No link wraps the "${title}" card`);
  return card;
}

function cardTitled(title: string): HTMLElement {
  const card = screen.getByText(title).closest<HTMLElement>('[data-slot="card"]');
  if (!card) throw new Error(`No card is titled "${title}"`);
  return card;
}

afterEach(() => {
  onlineManager.setOnline(true);
});

beforeEach(() => {
  api = stubApiFetch();
  serveFacets({
    program: {
      buckets: [
        { value: 'Upstream', count: 30 },
        { value: 'Downstream', count: 12 },
      ],
      missing_count: 0,
    },
    site: { buckets: [{ value: 'Basel', count: 25 }], missing_count: 17 },
    product: { buckets: [{ value: 'mAb-1', count: 20 }], missing_count: 22 },
  });
  api.on('get', '/api/ingestions', { jobs: [], total: 5, limit: 1, offset: 0, has_more: false });
  api.on('get', '/api/runs', {
    runs: [runListItemFixture({ id: 'run-1', name: 'Fermentation 12' })],
    total: 1,
    limit: 200,
    offset: 0,
  });
  serveAnalyses(analysis());
});

describe('analytics summary', () => {
  it('reports the workspace KPIs the dashboard reports', async () => {
    await renderSummary();

    await screen.findByText('42');
    expect(within(kpiCard('Runs in workspace')).getByText('42')).toBeInTheDocument();
    expect(within(kpiCard('Completed runs')).getByText('17')).toBeInTheDocument();
    expect(within(kpiCard('Ingestions, last 7 days')).getByText('5')).toBeInTheDocument();
    expect(api.requestsTo('get', '/api/runs/facets')).toHaveLength(2);
  });

  it('lists analyses with their result labels, run links and warning counts', async () => {
    const studyResponse = {
      ...analysis({
        analysis_type: 'scientific_scalar',
        method_version: 'last:v1',
        results: [
          {
            id: 'result-1',
            analysis_run_id: 'analysis-1',
            result_type: 'scientific_scalar',
            created_at: '2026-08-10T09:00:00Z',
            measurement_type_id: null,
            variable_code: null,
            variable_display_name: 'Product concentration',
            scalar_outputs: { value: 2.86, unit: 'g/L' },
            series_outputs: null,
            window_outputs: null,
            warnings: null,
          },
        ],
        warnings: [
          { code: 'unit_mismatch', message: 'Units differ.' },
          { code: 'missing_phase', message: 'No phase context.' },
        ],
      }),
      study_response: {
        experiment_id: 'ffffffff-1111-4222-8333-444444444444',
        experiment_name: 'FP-510 methanol setpoint optimization',
        response_id: 'ffffffff-1111-4222-8333-444444444445',
        response_label: 'Product at harvest',
      },
    };
    serveAnalyses(
      studyResponse,
      analysis({ id: 'analysis-2', run_id: 'run-unlisted', analysis_type: 'yield' })
    );
    await renderSummary();

    const named = (await screen.findByText('Fermentation 12')).closest('tr');
    if (!named) throw new Error('The analysis row is not a table row');
    expect(within(named).getByRole('link', { name: 'Fermentation 12' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    expect(named).toHaveTextContent('Product at harvest · Last observation · 2.86 g/L');
    expect(named).toHaveTextContent('Product concentration');
    expect(
      within(named).getByRole('link', { name: 'FP-510 methanol setpoint optimization' })
    ).toHaveAttribute('href', '/experiments/ffffffff-1111-4222-8333-444444444444?tab=results');
    expect(within(named).getByText('completed')).toBeInTheDocument();
    expect(within(named).getByText('2')).toBeInTheDocument();
    // The rendered timestamp is locale- and zone-dependent; the machine-readable one is not.
    expect(within(named).getByText(/2026/).closest('time')).toHaveAttribute(
      'dateTime',
      '2026-08-10T09:00:00Z'
    );

    expect(screen.getByRole('link', { name: 'run-unlisted' })).toHaveAttribute(
      'href',
      '/runs/run-unlisted'
    );
  });

  it('guides an empty workspace to its runs instead of showing sample rows', async () => {
    serveAnalyses();
    await renderSummary();

    expect(
      await screen.findByText(/No analyses in this workspace yet/, { exact: false })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Browse runs' })).toHaveAttribute('href', '/runs');
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('names an analysis with no run rather than inventing a link', async () => {
    serveAnalyses(analysis({ run_id: null }));
    await renderSummary();

    const row = (await screen.findByText('Not linked to a run')).closest('tr');
    if (!row) throw new Error('The analysis row is not a table row');
    expect(within(row).queryByRole('link')).not.toBeInTheDocument();
  });

  it('draws one facet bar per bucket, each scaled within its own facet', async () => {
    const { container } = await renderSummary();

    expect(await screen.findByText('Upstream')).toBeInTheDocument();
    expect(screen.getByText('Basel')).toBeInTheDocument();
    expect(screen.getByText('mAb-1')).toBeInTheDocument();

    await waitFor(() => {
      const bars = container.querySelectorAll<HTMLElement>('[data-testid="facet-bar"]');
      expect([...bars].map((bar) => bar.style.width)).toEqual(['100%', '40%', '100%', '100%']);
    });
  });

  it('offers a way to compare runs', async () => {
    await renderSummary();

    expect(await screen.findByRole('link', { name: /Compare runs/ })).toHaveAttribute(
      'href',
      '/analytics/compare'
    );
  });

  it('scales the bars off the largest bucket even when they arrive out of order', async () => {
    serveFacets({
      program: {
        buckets: [
          { value: 'Downstream', count: 12 },
          { value: 'Upstream', count: 30 },
        ],
        missing_count: 0,
      },
    });
    const { container } = await renderSummary();

    await screen.findByText('Downstream');
    await waitFor(() => {
      const bars = container.querySelectorAll<HTMLElement>('[data-testid="facet-bar"]');
      expect([...bars].map((bar) => bar.style.width)).toEqual(['40%', '100%']);
    });
  });

  it('reports a failed analyses list instead of claiming the workspace is empty', async () => {
    api.on('get', '/api/analysis-runs', refusal(500, 'Analyses unreachable'));
    await renderSummary();

    const card = cardTitled('Recent analyses');
    expect(await within(card).findByText('Analyses unreachable')).toBeInTheDocument();
    expect(screen.queryByText(/No analyses in this workspace yet/)).not.toBeInTheDocument();

    serveAnalyses(analysis());
    await userEvent.click(within(card).getByRole('button', { name: 'Retry' }));
    expect(await within(card).findByRole('link', { name: 'Fermentation 12' })).toBeInTheDocument();
  });

  it('falls back to run ids and says so when the run list fails, then recovers on retry', async () => {
    api.on(
      'get',
      '/api/runs',
      inTurn(refusal(500, 'Runs unreachable'), {
        runs: [runListItemFixture({ id: 'run-1', name: 'Fermentation 12' })],
        total: 1,
        limit: 200,
        offset: 0,
      })
    );
    await renderSummary();

    expect(await screen.findByRole('link', { name: 'run-1' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    expect(screen.getByText('Runs unreachable')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Fermentation 12')).toBeInTheDocument();
    expect(screen.queryByText('Runs unreachable')).not.toBeInTheDocument();
  });

  it('offers a retry rather than an empty breakdown when facets fail', async () => {
    api.on('get', '/api/runs/facets', refusal(500, 'Facets unreachable'));
    await renderSummary();

    const card = cardTitled('Run breakdown');
    expect(await within(card).findByText('Facets unreachable')).toBeInTheDocument();
    expect(screen.queryByText('No program recorded')).not.toBeInTheDocument();

    serveFacets({ site: { buckets: [{ value: 'Basel', count: 25 }], missing_count: 17 } });
    await userEvent.click(within(card).getByRole('button', { name: 'Retry' }));
    expect(await within(card).findByText('Basel')).toBeInTheDocument();
  });

  it('shows placeholders, not an empty workspace, while queries are paused offline', async () => {
    onlineManager.setOnline(false);
    const { container } = await renderSummary();

    await waitFor(() => {
      expect(container.querySelectorAll('[data-slot="skeleton"]').length).toBeGreaterThan(0);
    });
    expect(screen.queryByText(/No analyses in this workspace yet/)).not.toBeInTheDocument();
    expect(screen.queryByText('No program recorded')).not.toBeInTheDocument();
  });
});
