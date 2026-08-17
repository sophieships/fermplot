import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/api/errors';
import type {
  AnalysisRunListItem,
  DerivedMetricListResponse,
  DerivedMetricRead,
} from '@/lib/validation/analysis.schema';
import { AnalysisTab } from '../analysis-tab';

const state = vi.hoisted(() => ({ workspaceRole: 'scientist' as string | null }));

vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: {
    derivedMetrics: vi.fn(),
    list: vi.fn(),
    create: vi.fn(),
    recompute: vi.fn(),
  },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: {
      active_workspace: state.workspaceRole ? { role: state.workspaceRole } : null,
    },
  }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const { analysisAPI } = await import('@/lib/api/endpoints/analysis');
const { toast } = await import('sonner');

const listDerived = vi.mocked(analysisAPI.derivedMetrics);
const listRuns = vi.mocked(analysisAPI.list);
const createRun = vi.mocked(analysisAPI.create);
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
  requested: DerivedMetricListResponse['requested_quality_filter'] = ['good', 'suspect']
): DerivedMetricListResponse {
  return {
    run_id: runId,
    requested_quality_filter: requested,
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
    expect(screen.getByText('0.4167')).toBeInTheDocument();
    expect(screen.getByText('growth_rate.v2')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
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
    // The risk the backend's latest_for_run creates: requesting `good` drops rows computed
    // over good+suspect, so an empty list must not read as "no analysis".
    listDerived.mockResolvedValue(derivedResponse([], ['good']));
    listRuns.mockResolvedValue(runsResponse([analysisRun()]));
    renderTab();

    expect(await screen.findByTestId('analysis-filter-mismatch')).toHaveTextContent(
      'This run also has analysis computed over good, suspect'
    );
    expect(screen.getByTestId('analysis-metrics-empty')).toHaveTextContent(
      'No derived metrics were computed for quality good.'
    );
  });

  it('disables both writes for a principal below scientist', async () => {
    state.workspaceRole = 'technician';
    renderTab();

    const run = await screen.findByRole('button', { name: 'Run analysis' });
    const recomputeButton = screen.getByRole('button', { name: 'Recompute' });
    expect(run).toBeDisabled();
    expect(recomputeButton).toBeDisabled();
    expect(run).toHaveAttribute(
      'title',
      'Running analysis needs the scientist role in this workspace.'
    );
    expect(
      screen.getByText('Running analysis needs the scientist role in this workspace.')
    ).toBeInTheDocument();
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

  it('refreshes metrics and history after a recompute', async () => {
    listDerived.mockResolvedValue(derivedResponse([]));
    recompute.mockResolvedValue({ analysis_run: analysisRun(), metrics: [metric()] });
    renderTab();

    await userEvent.click(await screen.findByRole('button', { name: 'Recompute' }));

    await waitFor(() => expect(listDerived).toHaveBeenCalledTimes(2));
    expect(recompute).toHaveBeenCalledWith(runId, { quality: 'good,suspect' });
    expect(listRuns).toHaveBeenCalledTimes(2);
    expect(toast.success).toHaveBeenCalledWith('Recomputed 1 derived metrics.');
  });

  it('refreshes both queries after running an analysis', async () => {
    createRun.mockResolvedValue(analysisRun());
    renderTab();

    await userEvent.click(await screen.findByRole('button', { name: 'Run analysis' }));

    await waitFor(() => expect(listRuns).toHaveBeenCalledTimes(2));
    expect(createRun).toHaveBeenCalledWith({ run_id: runId, quality: 'good,suspect' });
    expect(listDerived).toHaveBeenCalledTimes(2);
  });

  it('reports a rejected write as a permission toast', async () => {
    // Enforcement dormant, so the controls stay live and the server has the last word.
    state.workspaceRole = null;
    recompute.mockRejectedValue(new APIError(403, 'Forbidden', { code: 'permission_denied' }));
    renderTab();

    const recomputeButton = await screen.findByRole('button', { name: 'Recompute' });
    expect(recomputeButton).toBeEnabled();
    await userEvent.click(recomputeButton);

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Running analysis needs the scientist role in this workspace.'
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
