import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError, TimeoutError } from '@/lib/api/errors';
import type {
  AnalysisRunListItem,
  DerivedMetricListResponse,
  DerivedMetricRead,
} from '@/lib/validation/analysis.schema';
import { AnalysisTab } from '../analysis-tab';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const state = vi.hoisted(() => ({ workspaceRole: 'scientist' as string | null }));

vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: {
    derivedMetrics: vi.fn(),
    list: vi.fn(),
    recompute: vi.fn(),
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: {
      active_workspace: state.workspaceRole ? { role: state.workspaceRole } : null,
    },
  }),
}));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const { analysisAPI } = await import('@/lib/api/endpoints/analysis');
const { toast } = await import('sonner');

const listDerived = vi.mocked(analysisAPI.derivedMetrics);
const listRuns = vi.mocked(analysisAPI.list);
const recompute = vi.mocked(analysisAPI.recompute);

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

function metric(overrides: Partial<DerivedMetricRead> = {}): DerivedMetricRead {
  return {
    id: 'metric-1',
    run_id: runId,
    result_type: 'growth_rate',
    variable_code: 'od_600',
    variable_display_name: 'OD 600',
    method_version: 'growth_rate.v2',
    version: 3,
    stale: false,
    value_numeric: 0.4166666,
    value_json: { scalar_outputs: { growth_rate: 0.4166666 } },
    computed_quality_filter: ['good', 'suspect'],
    created_at: '2026-08-10T09:00:00Z',
    ...overrides,
  };
}

function analysisRun(overrides: Partial<AnalysisRunListItem> = {}): AnalysisRunListItem {
  return {
    id: 'analysis-1',
    run_id: runId,
    analysis_type: 'growth_rate',
    method_version: 'growth_rate.v2',
    quality_filter: ['good', 'suspect'],
    warnings: null,
    status: 'completed',
    created_at: '2026-08-10T09:00:00Z',
    created_by: 'scientist',
    ...overrides,
  };
}

function derivedResponse(
  metrics: DerivedMetricRead[],
  requested: DerivedMetricListResponse['requested_quality_filter'] = ['good', 'suspect'],
  computed: DerivedMetricListResponse['computed_quality_filters'] = metrics.length > 0
    ? [requested]
    : []
): DerivedMetricListResponse {
  return {
    run_id: runId,
    requested_quality_filter: requested,
    computed_quality_filters: computed,
    metrics,
    total: metrics.length,
  };
}

function runsResponse(analysisRuns: AnalysisRunListItem[]) {
  return {
    analysis_runs: analysisRuns,
    total: analysisRuns.length,
    limit: 20,
    offset: 0,
    has_more: false,
  };
}

function renderTab(): RenderResult {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AnalysisTab runId={runId} />
    </QueryClientProvider>
  );
}

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

describe('AnalysisTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.workspaceRole = 'scientist';
    listDerived.mockResolvedValue(derivedResponse([]));
    listRuns.mockResolvedValue(runsResponse([]));
  });

  it('reports a run with no analysis at all', async () => {
    renderTab();

    expect(screen.queryByTestId('analysis-metrics-empty')).not.toBeInTheDocument();
    expect(await screen.findByTestId('analysis-metrics-empty')).toHaveTextContent(
      'No analysis yet for this run.'
    );
    expect(screen.queryByTestId('analysis-filter-mismatch')).not.toBeInTheDocument();
    expect(listDerived).toHaveBeenCalledWith(runId, { quality: 'good,suspect' });
  });

  it('shows the stale state with the reason curation changed', async () => {
    listDerived.mockResolvedValue(derivedResponse([metric({ stale: true })]));
    listRuns.mockResolvedValue(runsResponse([analysisRun()]));
    renderTab();

    const stale = await screen.findByText('Stale');
    expect(stale).toHaveAttribute('title', 'curation changed since this was computed');
    const row = screen.getByTestId('analysis-metric-metric-1');
    expect(row).toHaveTextContent('0.4167');
    expect(row).toHaveTextContent('growth_rate.v2');
    expect(within(row).getByText('3')).toBeInTheDocument();
  });

  it('renders a series-only metric without inventing a scalar', async () => {
    listDerived.mockResolvedValue(
      derivedResponse([
        metric({
          id: 'metric-peaks',
          result_type: 'peaks',
          value_numeric: null,
          value_json: { series_outputs: { peak_times: [1, 2] } },
        }),
      ])
    );
    renderTab();

    expect(await screen.findByText('series')).toBeInTheDocument();
  });

  it('explains an empty table when the run was computed under another filter', async () => {
    listDerived.mockImplementation(async (_id, params) =>
      params?.quality === 'good'
        ? derivedResponse([], ['good'], [['good', 'suspect']])
        : derivedResponse([metric()])
    );
    listRuns.mockResolvedValue(runsResponse([analysisRun()]));
    renderTab();

    await screen.findByText('OD 600');
    await userEvent.click(screen.getByRole('checkbox', { name: 'Suspect' }));

    expect(await screen.findByTestId('analysis-filter-mismatch')).toHaveTextContent(
      'This run also has an analysis run recorded over good, suspect'
    );
    expect(screen.getByTestId('analysis-metrics-empty')).toHaveTextContent(
      'No derived metrics were computed for quality good.'
    );
  });

  it('disables both writes for a principal below scientist but still shows the metrics', async () => {
    state.workspaceRole = 'technician';
    listDerived.mockResolvedValue(derivedResponse([metric()]));
    renderTab();

    const run = await screen.findByRole('button', { name: 'Run analysis' });
    expect(run).toBeDisabled();
    const reason = 'Running analysis needs the scientist role in this workspace.';
    expect(screen.getAllByTitle(reason)).toHaveLength(1);
    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(await screen.findByText('OD 600')).toBeInTheDocument();
  });

  it('labels a scalar value with the unit the API sent', async () => {
    listDerived.mockResolvedValue(
      derivedResponse([
        metric({ unit: '1/h' }),
        metric({
          id: 'metric-yield',
          result_type: 'yield',
          unit: null,
          value_numeric: 0.82,
          value_json: { scalar_outputs: { yield: 0.82 } },
        }),
      ])
    );
    renderTab();

    const growth = await screen.findByTestId('analysis-metric-metric-1');
    expect(growth).toHaveTextContent('0.4167');
    expect(within(growth).getByText('1/h')).toBeInTheDocument();
    const unlabelled = screen.getByTestId('analysis-metric-metric-yield');
    expect(unlabelled.querySelectorAll('td')[2]).toHaveTextContent(/^0\.82$/);
  });

  it('does not label a series-only row with a unit', async () => {
    listDerived.mockResolvedValue(
      derivedResponse([
        metric({
          result_type: 'peaks',
          unit: 'g/L',
          value_numeric: null,
          value_json: { series_outputs: { peak_times: [1, 2] } },
        }),
      ])
    );
    renderTab();

    const row = await screen.findByTestId('analysis-metric-metric-1');
    expect(row).toHaveTextContent('series');
    expect(row).not.toHaveTextContent('g/L');
  });

  it('marks a metric whose own computation recorded warnings and reveals their text', async () => {
    listDerived.mockResolvedValue(
      derivedResponse([
        metric({
          value_json: {
            scalar_outputs: { growth_rate: 0.4166666 },
            warnings: [
              { code: 'sparse_data', message: 'growth_rate has too few points.', detail: {} },
            ],
          },
        }),
        metric({
          id: 'metric-clean',
          value_json: { scalar_outputs: { growth_rate: 0.4166666 }, warnings: [] },
        }),
      ])
    );
    renderTab();

    const flagged = await screen.findByTestId('analysis-metric-metric-1');
    const trigger = within(flagged).getByRole('button', { name: '1 warning' });
    expect(screen.queryByText('growth_rate has too few points.')).not.toBeInTheDocument();
    await userEvent.click(trigger);
    expect(await screen.findByText('growth_rate has too few points.')).toBeInTheDocument();

    const clean = screen.getByTestId('analysis-metric-metric-clean');
    expect(within(clean).queryByRole('button')).not.toBeInTheDocument();
    expect(clean).toHaveTextContent('None');
  });

  it('does not claim a row is clean when nothing recorded its warnings', async () => {
    listDerived.mockResolvedValue(
      derivedResponse([metric({ value_json: { scalar_outputs: { growth_rate: 0.4 } } })])
    );
    renderTab();

    const row = await screen.findByTestId('analysis-metric-metric-1');
    expect(row).not.toHaveTextContent('None');
    const cell = row.querySelectorAll('td')[6];
    expect(cell).toHaveTextContent('--');
    expect(within(cell as HTMLElement).getByTitle(/did not reach the client/)).toBeInTheDocument();
  });

  it('expands the warnings an analysis run recorded', async () => {
    listRuns.mockResolvedValue(
      runsResponse([
        analysisRun({
          warnings: [
            { code: 'unit_mismatch', message: 'yield used mismatched units.', detail: {} },
            { code: 'sparse_data', message: 'growth_rate has too few points.', detail: {} },
          ],
        }),
      ])
    );
    renderTab();

    const trigger = await screen.findByRole('button', { name: '2 warnings' });
    expect(screen.queryByText('yield used mismatched units.')).not.toBeInTheDocument();
    await userEvent.click(trigger);
    expect(await screen.findByText('yield used mismatched units.')).toBeInTheDocument();
    expect(screen.getByText('growth_rate has too few points.')).toBeInTheDocument();
  });

  it('shows the recomputed metrics without a reload', async () => {
    listDerived.mockResolvedValueOnce(derivedResponse([]));
    listDerived.mockResolvedValue(derivedResponse([metric()]));
    recompute.mockResolvedValue({ analysis_run: analysisRun(), metrics: [metric()] });
    renderTab();

    await screen.findByTestId('analysis-metrics-empty');
    await userEvent.click(screen.getByRole('button', { name: 'Run analysis' }));

    expect(await screen.findByText('OD 600')).toBeInTheDocument();
    expect(recompute).toHaveBeenCalledWith(runId, { quality: 'good,suspect' });
    expect(listRuns).toHaveBeenCalledTimes(2);
    expect(toast.success).toHaveBeenCalledWith('Recomputed 1 derived metric.');
  });

  it('reports a recompute that produced nothing, with the reason', async () => {
    recompute.mockResolvedValue({
      analysis_run: analysisRun({
        warnings: [
          {
            code: 'missing_role',
            message: "No active measurement type with analysis role 'product' was available.",
            detail: {},
          },
        ],
      }),
      metrics: [],
    });
    renderTab();

    await userEvent.click(await screen.findByRole('button', { name: 'Run analysis' }));

    await waitFor(() =>
      expect(toast.warning).toHaveBeenCalledWith(
        expect.stringContaining('Recompute produced no derived metrics.')
      )
    );
    expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining("role 'product'"));
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('computes and displays metrics with one Run analysis click', async () => {
    recompute.mockResolvedValue({ analysis_run: analysisRun(), metrics: [metric()] });
    listDerived.mockResolvedValueOnce(derivedResponse([])).mockResolvedValue(derivedResponse([metric()]));
    renderTab();
    await screen.findByTestId('analysis-metrics-empty');
    await userEvent.click(screen.getByRole('button', { name: 'Run analysis' }));
    expect(await screen.findByText('OD 600')).toBeInTheDocument();
    expect(recompute).toHaveBeenCalledWith(runId, { quality: 'good,suspect' });
    expect(recompute).toHaveBeenCalledTimes(1);
  });

  it('opens the filter the newest derived metrics were computed under and keeps a later choice', async () => {
    let resolveSecond: (value: DerivedMetricListResponse) => void = () => {};
    listDerived.mockImplementation((_id, params) =>
      params?.quality === 'good'
        ? new Promise((resolve) => {
            resolveSecond = resolve;
          })
        : Promise.resolve(derivedResponse([], ['good', 'suspect'], [['good'], ['good', 'suspect']]))
    );
    listRuns.mockResolvedValue(runsResponse([analysisRun({ quality_filter: ['good'] })]));
    renderTab();

    await waitFor(() => expect(listDerived).toHaveBeenCalledWith(runId, { quality: 'good' }));
    expect(screen.queryByTestId('analysis-metrics-empty')).not.toBeInTheDocument();
    resolveSecond(derivedResponse([metric({ computed_quality_filter: ['good'] })], ['good'], [['good'], ['good', 'suspect']]));

    expect(await screen.findByText('OD 600')).toBeInTheDocument();
    expect(screen.getByText('Requested quality: good.')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Suspect' })).not.toBeChecked();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Suspect' }));
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Suspect' })).toBeChecked());
    expect(listDerived).toHaveBeenCalledTimes(2);
    expect(await screen.findByTestId('analysis-filter-mismatch')).toHaveTextContent(
      'This run also has an analysis run recorded over good'
    );
  });

  it('reports a rejected write as a permission toast', async () => {
    state.workspaceRole = null;
    recompute.mockRejectedValue(
      new APIError(403, 'Forbidden', { detail: { code: 'workspace_permission_denied' } })
    );
    renderTab();

    const recomputeButton = await screen.findByRole('button', { name: 'Run analysis' });
    expect(recomputeButton).toBeEnabled();
    await userEvent.click(recomputeButton);

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Running analysis needs the scientist role in this workspace.'
      )
    );
  });

  it('reports a failed metrics read instead of an empty table', async () => {
    listDerived.mockRejectedValue(new APIError(500, 'Server Error'));
    renderTab();

    expect(await screen.findByText('Derived metrics could not load.')).toBeInTheDocument();
    expect(screen.queryByTestId('analysis-metrics-empty')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(listDerived).toHaveBeenCalledTimes(2));
  });

  it('reports a failed history read instead of claiming the run has no analysis', async () => {
    listRuns.mockRejectedValue(new APIError(500, 'Server Error'));
    listDerived.mockResolvedValue(derivedResponse([metric()]));
    renderTab();

    expect(await screen.findByText('Analysis runs could not load.')).toBeInTheDocument();
    expect(screen.queryByText('No analysis runs recorded yet.')).not.toBeInTheDocument();
    expect(screen.getByText('OD 600')).toBeInTheDocument();
  });

  it('reports no derived metrics for the run when the history failed', async () => {
    listRuns.mockRejectedValue(new APIError(500, 'Server Error'));
    renderTab();

    expect(await screen.findByTestId('analysis-metrics-empty')).toHaveTextContent(
      /^No derived metrics for this run\. Run analysis to compute them\.$/
    );
  });

  it('points at Run analysis when a run was analysed but has no derived metrics', async () => {
    listRuns.mockResolvedValue(runsResponse([analysisRun()]));
    renderTab();

    expect(await screen.findByTestId('analysis-metrics-empty')).toHaveTextContent(
      'Run analysis to compute them.'
    );
    expect(screen.queryByTestId('analysis-filter-mismatch')).not.toBeInTheDocument();
  });

  it('does not offer a viewer a run with only study response calculations as missing metrics', async () => {
    state.workspaceRole = 'viewer';
    listRuns.mockResolvedValue(runsResponse([
      analysisRun({ id: 'scalar-1', analysis_type: 'scientific_scalar', method_version: 'max:v1', quality_filter: ['good'] }),
      analysisRun({ id: 'scalar-2', analysis_type: 'scientific_scalar', method_version: 'last:v1', quality_filter: ['good'] }),
    ]));
    renderTab();

    expect(await screen.findByTestId('analysis-metrics-empty')).toHaveTextContent(
      /^No derived metrics for this run\.$/
    );
    expect(listDerived).toHaveBeenCalledWith(runId, { quality: 'good,suspect' });
    expect(listDerived).not.toHaveBeenCalledWith(runId, { quality: 'good' });
    expect(screen.getByRole('checkbox', { name: 'Suspect' })).toBeChecked();
    const history = screen.getByTestId('analysis-run-history');
    expect(within(history).getByText('Study response: Maximum')).toBeInTheDocument();
    expect(within(history).getByText('Study response: Last observation')).toBeInTheDocument();
  });

  it('offers the first page when a later history page fails', async () => {
    const firstPage = Array.from({ length: 20 }, (_, index) =>
      analysisRun({ id: `analysis-${index + 1}` })
    );
    listRuns.mockImplementation(async (params) => {
      if (params?.offset === 20) throw new APIError(500, 'Server Error');
      return { ...runsResponse(firstPage), total: 21, has_more: true };
    });
    renderTab();

    const pages = await screen.findByRole('navigation', { name: 'Analysis run pages' });
    await userEvent.click(within(pages).getByRole('button', { name: 'Next' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Back to the first page' }));

    expect(
      await within(await screen.findByRole('navigation', { name: 'Analysis run pages' })).findByText('Page 1 of 2')
    ).toBeInTheDocument();
  });

  it('re-reads the newest computed filter on retry after the second read failed', async () => {
    let computed: [['good']] | [['bad'], ['good']] = [['good']];
    let failSecond = true;
    listDerived.mockImplementation(async (_id, params) => {
      if (params?.quality === 'good,suspect') return derivedResponse([], ['good', 'suspect'], computed);
      if (params?.quality === 'good' && failSecond) throw new APIError(500, 'Server Error');
      const requested = params?.quality === 'bad' ? (['bad'] as const) : (['good'] as const);
      return derivedResponse([metric({ id: `metric-${requested[0]}` })], [...requested], computed);
    });
    renderTab();

    await screen.findByText('Derived metrics could not load.');
    computed = [['bad'], ['good']];
    failSecond = false;
    await userEvent.click(screen.getAllByRole('button', { name: 'Try again' })[0]);

    expect(await screen.findByTestId('analysis-metric-metric-bad')).toBeInTheDocument();
    expect(screen.getByText('Requested quality: bad.')).toBeInTheDocument();
  });

  it('pages the analysis history by offset', async () => {
    const firstPage = Array.from({ length: 20 }, (_, index) =>
      analysisRun({ id: `analysis-${index + 1}`, analysis_type: 'scientific_scalar', method_version: 'max:v1' })
    );
    listRuns.mockImplementation(async (params) =>
      params?.offset === 20
        ? { ...runsResponse([analysisRun({ id: 'analysis-21' })]), total: 21, offset: 20 }
        : { ...runsResponse(firstPage), total: 21, has_more: true }
    );
    renderTab();

    const pages = await screen.findByRole('navigation', { name: 'Analysis run pages' });
    expect(within(pages).getByText('Page 1 of 2')).toBeInTheDocument();
    expect(within(screen.getByTestId('analysis-run-history')).getAllByRole('listitem')).toHaveLength(20);
    await userEvent.click(within(pages).getByRole('button', { name: 'Next' }));

    expect(await within(pages).findByText('Page 2 of 2')).toBeInTheDocument();
    expect(listRuns).toHaveBeenLastCalledWith({ run_id: runId, limit: 20, offset: 20 });
    expect(within(screen.getByTestId('analysis-run-history')).getAllByRole('listitem')).toHaveLength(1);
    expect(listDerived).toHaveBeenCalledTimes(1);
  });

  it('marks a fresh metric current and raises no mismatch note', async () => {
    listDerived.mockResolvedValue(derivedResponse([metric({ stale: false })]));
    listRuns.mockResolvedValue(runsResponse([analysisRun()]));
    renderTab();

    expect(await screen.findByText('Current')).toBeInTheDocument();
    expect(screen.queryByText('Stale')).not.toBeInTheDocument();
    expect(screen.queryByTestId('analysis-filter-mismatch')).not.toBeInTheDocument();
  });

  it('renders a zero metric as zero and an unproducible scalar as blank', async () => {
    listDerived.mockResolvedValue(
      derivedResponse([
        metric({ id: 'metric-zero', value_numeric: 0 }),
        metric({
          id: 'metric-failed',
          value_numeric: null,
          value_json: { scalar_outputs: {}, series_outputs: {} },
        }),
      ])
    );
    renderTab();

    const zero = await screen.findByTestId('analysis-metric-metric-zero');
    expect(zero).toHaveTextContent('0');
    expect(screen.getByTestId('analysis-metric-metric-failed')).toHaveTextContent('--');
    expect(screen.queryByText('series')).not.toBeInTheDocument();
  });

  it('surfaces a 422 analysis diagnostic verbatim', async () => {
    recompute.mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', {
        detail: 'Analysis requires at least one measurement',
      })
    );
    renderTab();

    await userEvent.click(await screen.findByRole('button', { name: 'Run analysis' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Analysis requires at least one measurement')
    );
  });

  it('keeps the writes live for a role the ladder has not heard of', async () => {
    state.workspaceRole = 'auditor';
    renderTab();

    expect(await screen.findByRole('button', { name: 'Run analysis' })).toBeEnabled();
  });

  it('waits for the history before claiming the run has no analysis', async () => {
    let resolveHistory: (value: ReturnType<typeof runsResponse>) => void = () => {};
    listRuns.mockReturnValue(
      new Promise((resolve) => {
        resolveHistory = resolve;
      }) as ReturnType<typeof listRuns>
    );
    renderTab();

    expect(await screen.findByTestId('analysis-metrics-empty')).not.toHaveTextContent(
      'No analysis yet'
    );

    resolveHistory(runsResponse([]));
    await waitFor(() =>
      expect(screen.getByTestId('analysis-metrics-empty')).toHaveTextContent(
        'No analysis yet for this run.'
      )
    );
  });

  it('says a timed-out write may still have been applied', async () => {
    recompute.mockRejectedValue(new TimeoutError('Request timed out after 30000ms', 30000));
    renderTab();

    await userEvent.click(await screen.findByRole('button', { name: 'Run analysis' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        expect.stringContaining('may still have been analysed')
      )
    );
  });

  it('re-reads metrics when the quality filter changes', async () => {
    renderTab();

    await screen.findByTestId('analysis-metrics-empty');
    await userEvent.click(screen.getByRole('checkbox', { name: 'Bad' }));

    await waitFor(() =>
      expect(listDerived).toHaveBeenCalledWith(runId, { quality: 'good,suspect,bad' })
    );
  });

  it('does not record a second write while the first is in flight', async () => {
    recompute.mockReturnValue(new Promise(() => {}) as ReturnType<typeof recompute>);
    renderTab();

    const button = await screen.findByRole('button', { name: 'Run analysis' });
    await userEvent.click(button);
    expect(button).toBeDisabled();
    await userEvent.click(button);

    expect(recompute).toHaveBeenCalledTimes(1);
  });

  it('keeps the last selected quality value checked', async () => {
    renderTab();

    await screen.findByTestId('analysis-metrics-empty');
    await userEvent.click(screen.getByRole('checkbox', { name: 'Suspect' }));
    await waitFor(() => expect(listDerived).toHaveBeenCalledWith(runId, { quality: 'good' }));

    const good = screen.getByRole('checkbox', { name: 'Good' });
    expect(good).toBeDisabled();
    expect(good).toHaveAttribute('title', 'Analysis needs at least one quality value.');
  });
});
