import { QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { jsonResponse } from '@/__tests__/json-response';
import { createTestQueryClient } from '@/__tests__/query-client';
import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import { APIError } from '@/lib/api/errors';
import { AnalysisTab } from '../analysis-tab';
import { fixtureSuggestedGrowth, SUGGESTION_RUN_ID as runId } from './growth-suggestion-fixtures';

vi.mock(
  '@/lib/api/endpoints/analysis',
  () =>
    ({
      analysisAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        growthSuggestion: vi.fn(),
        getData: vi.fn<typeof runsAPI.getData>(() => new Promise(() => {})),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

const { analysisAPI } = await import('@/lib/api/endpoints/analysis');
const { runsAPI } = await import('@/lib/api/endpoints/runs');

const listRuns = vi.mocked(analysisAPI.list);

function analysisRun(overrides: Partial<AnalysisRunListItem> = {}): AnalysisRunListItem {
  return {
    id: 'analysis-1',
    run_id: runId,
    analysis_type: 'growth_rate',
    method_version: 'growth_rate.v2',
    input_query: null,
    parameters: null,
    results: [],
    quality_filter: ['good', 'suspect'],
    warnings: null,
    status: 'completed',
    created_at: '2026-08-10T09:00:00Z',
    created_by: 'scientist',
    ...overrides,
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
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <AnalysisTab runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} />
    </QueryClientProvider>
  );
}

describe('AnalysisTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.growthSuggestion).mockResolvedValue(fixtureSuggestedGrowth());
    listRuns.mockResolvedValue(runsResponse([]));
  });

  it('shows the suggested growth window above the analysis runs', async () => {
    renderTab();

    expect(await screen.findByTestId('growth-suggestion-result')).toHaveTextContent(
      'Exploratory log-linear rate of Dry Cell Weight0.4167 1/h'
    );
    const headings = screen.getAllByText(/^(Suggested growth window|Analysis runs)$/);
    expect(headings.map((heading) => heading.textContent)).toEqual([
      'Suggested growth window',
      'Analysis runs',
    ]);
  });

  it('reports a run with no analysis runs', async () => {
    renderTab();

    expect(await screen.findByText('No analysis runs recorded yet.')).toBeInTheDocument();
  });

  it('shows a neutral badge for a new analysis status', async () => {
    const unfamiliar = analysisRun();
    Reflect.set(unfamiliar, 'status', 'partial');
    listRuns.mockResolvedValue(runsResponse([unfamiliar]));

    renderTab();

    expect(await screen.findByText('Unknown status')).toBeInTheDocument();
  });

  it('lists each analysis run with its kind and quality filter', async () => {
    listRuns.mockResolvedValue(
      runsResponse([
        analysisRun({
          id: 'scalar-1',
          analysis_type: 'scientific_scalar',
          method_version: 'max:v1',
          quality_filter: ['good'],
        }),
        analysisRun({
          id: 'scalar-2',
          analysis_type: 'scientific_scalar',
          method_version: 'last:v1',
        }),
      ])
    );
    renderTab();

    const history = await screen.findByTestId('analysis-run-history');
    expect(within(history).getByText('Study response: Maximum')).toBeInTheDocument();
    expect(within(history).getByText('Study response: Last observation')).toBeInTheDocument();
    expect(within(history).getByText('quality good')).toBeInTheDocument();
    expect(within(history).getByText('quality good, suspect')).toBeInTheDocument();
  });

  it('shows quality filters that the client does not recognize', async () => {
    const { analysisAPI: realAPI } = await vi.importActual<
      typeof import('@/lib/api/endpoints/analysis')
    >('@/lib/api/endpoints/analysis');
    listRuns.mockImplementation(realAPI.list);
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(
        jsonResponse(runsResponse([analysisRun({ quality_filter: ['good', 'great'] })]))
      );
    vi.stubGlobal('fetch', fetch);
    onTestFinished(() => {
      vi.unstubAllGlobals();
    });

    renderTab();

    expect(await screen.findByText('quality good, great')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('expands the warnings an analysis run recorded', async () => {
    listRuns.mockResolvedValue(
      runsResponse([
        analysisRun({
          warnings: [
            { code: 'unit_mismatch', message: 'Biomass units differ.', detail: {} },
            { code: 'sparse_data', message: 'growth_rate has too few points.', detail: {} },
          ],
        }),
      ])
    );
    renderTab();

    const trigger = await screen.findByRole('button', { name: '2 warnings' });
    expect(screen.queryByText('Biomass units differ.')).not.toBeInTheDocument();
    await userEvent.click(trigger);
    expect(await screen.findByText('Biomass units differ.')).toBeInTheDocument();
    expect(screen.getByText('growth_rate has too few points.')).toBeInTheDocument();
  });

  it('reports a failed history read instead of claiming the run has no analysis runs', async () => {
    listRuns.mockRejectedValueOnce(new APIError(500, 'Server Error'));
    renderTab();

    expect(
      await screen.findByText('The server could not complete that. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByText('No analysis runs recorded yet.')).not.toBeInTheDocument();
    expect(await screen.findByTestId('growth-suggestion-result')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('No analysis runs recorded yet.')).toBeInTheDocument();
  });

  it('tells a caller who lost access why the history is gone', async () => {
    listRuns.mockRejectedValue(
      new APIError(403, 'Forbidden', { detail: { code: 'workspace_permission_denied' } })
    );
    renderTab();

    expect(
      await screen.findByText("You no longer have access to this run's analysis in this workspace.")
    ).toBeInTheDocument();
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
      await within(
        await screen.findByRole('navigation', { name: 'Analysis run pages' })
      ).findByText('Page 1 of 2')
    ).toBeInTheDocument();
  });

  it('pages the analysis history by offset', async () => {
    const firstPage = Array.from({ length: 20 }, (_, index) =>
      analysisRun({ id: `analysis-${index + 1}` })
    );
    listRuns.mockImplementation(async (params) =>
      params?.offset === 20
        ? { ...runsResponse([analysisRun({ id: 'analysis-21' })]), total: 21, offset: 20 }
        : { ...runsResponse(firstPage), total: 21, has_more: true }
    );
    renderTab();

    const pages = await screen.findByRole('navigation', { name: 'Analysis run pages' });
    expect(within(pages).getByText('Page 1 of 2')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('analysis-run-history')).getAllByRole('listitem')
    ).toHaveLength(20);
    await userEvent.click(within(pages).getByRole('button', { name: 'Next' }));

    expect(await within(pages).findByText('Page 2 of 2')).toBeInTheDocument();
    expect(listRuns).toHaveBeenLastCalledWith({ run_id: runId, limit: 20, offset: 20 });
    expect(
      within(screen.getByTestId('analysis-run-history')).getAllByRole('listitem')
    ).toHaveLength(1);
  });
});
