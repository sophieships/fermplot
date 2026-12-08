import { QueryClientProvider } from '@tanstack/react-query';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import { APIError } from '@/lib/api/errors';
import { AnalysisTab } from '../analysis-tab';
import { analysisRun, carbonLedger, studyClosure } from './analysis-tab-fixtures';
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

function runsResponse(analysisRuns: AnalysisRunListItem[]) {
  return {
    analysis_runs: analysisRuns,
    total: analysisRuns.length,
    limit: 20,
    offset: 0,
    has_more: false,
  };
}

function renderTab() {
  return renderAt(
    '/',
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
    await renderTab();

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
    await renderTab();

    expect(await screen.findByText('No analysis runs recorded yet.')).toBeInTheDocument();
  });

  it('shows the latest retained closure and its completion time above the execution history', async () => {
    const latest = {
      ...studyClosure('Carbon recovery', { closure: carbonLedger }),
      older_execution_count: 1,
    };
    const older = {
      ...studyClosure('Carbon recovery', { value: 0.8, closure: carbonLedger }),
      id: 'older-closure',
      created_at: '2026-08-09T09:00:00Z',
    };
    listRuns.mockImplementation(async (params) =>
      runsResponse(params?.older_than ? [older] : [latest])
    );

    await renderTab();

    const card = await screen.findByRole('region', { name: /Carbon recovery/ });
    expect(within(card).getByText('0.9833 mol/mol')).toBeVisible();
    expect(within(card).getByText(/10 Aug 2026/)).toHaveAttribute(
      'datetime',
      '2026-08-10T09:00:00Z'
    );
    const history = screen.getByTestId('analysis-run-history');
    await userEvent.click(within(history).getByRole('button', { name: '1 older execution' }));
    expect(
      await within(history).findByText('Carbon recovery · Element closure · 0.8 mol/mol')
    ).toBeVisible();
    expect(screen.getAllByRole('region', { name: /Carbon recovery/ })).toEqual([card]);
  });

  it('shows the mass ratio in grams per gram in the analysis runs list', async () => {
    listRuns.mockResolvedValue(
      runsResponse([
        studyClosure('Mass recovery', { method: 'mass_closure:v1', basis: 'g/g', value: 1.012 }),
      ])
    );
    await renderTab();

    const history = await screen.findByTestId('analysis-run-history');
    expect(within(history).getByText('Mass recovery · Mass closure · 1.012 g/g')).toBeVisible();
  });

  it('shows a neutral badge for a new analysis status', async () => {
    const unfamiliar = analysisRun();
    Reflect.set(unfamiliar, 'status', 'partial');
    listRuns.mockResolvedValue(runsResponse([unfamiliar]));

    await renderTab();

    expect(await screen.findByText('Unknown status')).toBeInTheDocument();
  });

  it('shows the newest study response and discloses its earlier execution', async () => {
    const experimentId = 'ffffffff-1111-4222-8333-444444444444';
    const newest = {
      ...analysisRun({
        id: 'scalar-2',
        analysis_type: 'scientific_scalar',
        method_version: 'max:v1',
        quality_filter: ['good'],
        results: [
          {
            id: 'result-2',
            analysis_run_id: 'scalar-2',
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
      }),
      study_response: {
        experiment_id: experimentId,
        experiment_name: 'FP-510 methanol setpoint optimization',
        response_id: 'ffffffff-1111-4222-8333-444444444445',
        response_label: 'Product at harvest',
      },
      older_execution_count: 1,
    };
    const older = {
      ...newest,
      id: 'scalar-1',
      method_version: 'last:v1',
      created_at: '2026-08-09T09:00:00Z',
      results: [
        {
          ...newest.results[0],
          id: 'result-1',
          analysis_run_id: 'scalar-1',
          scalar_outputs: { value: 2.4, unit: 'g/L' },
        },
      ],
      older_execution_count: 0,
    };
    listRuns.mockImplementation(async (params) =>
      runsResponse(params?.older_than === newest.id ? [older] : [newest])
    );
    await renderTab();

    const history = await screen.findByTestId('analysis-run-history');
    expect(history).toHaveTextContent('Product at harvest · Maximum · 2.86 g/L');
    expect(history).toHaveTextContent('Product concentration');
    expect(
      within(history).getByRole('link', { name: 'FP-510 methanol setpoint optimization' })
    ).toHaveAttribute('href', `/experiments/${experimentId}?tab=results`);
    expect(history).toHaveTextContent('quality good');
    expect(within(history).getAllByRole('listitem')).toHaveLength(1);
    await userEvent.click(within(history).getByRole('button', { name: '1 older execution' }));
    expect(await within(history).findByText(/Last observation · 2\.4 g\/L/)).toBeVisible();
  });

  it.each([
    ['event_missing', 'The named event was not recorded for this run'],
    ['no_candidate_within_tolerance', 'No observation fell within the event tolerance'],
  ])('shows the missing harvest response reason %s', async (reason, message) => {
    const execution = analysisRun({
      analysis_type: 'scientific_scalar',
      method_version: 'event_value:v1',
      study_response: {
        experiment_id: 'ffffffff-1111-4222-8333-444444444444',
        experiment_name: 'Harvest study',
        response_id: 'ffffffff-1111-4222-8333-444444444445',
        response_label: 'Titer at harvest',
      },
      results: [
        {
          id: 'harvest-result',
          analysis_run_id: 'analysis-1',
          result_type: 'scientific_scalar',
          created_at: '2026-08-10T09:00:00Z',
          measurement_type_id: null,
          variable_code: null,
          variable_display_name: 'Product concentration',
          scalar_outputs: { outcome: 'missing', reason, value: null, unit: 'g/L' },
          series_outputs: null,
          window_outputs: null,
          warnings: null,
        },
      ],
    });
    listRuns.mockResolvedValue(runsResponse([execution]));
    await renderTab();

    const history = await screen.findByTestId('analysis-run-history');
    expect(history).toHaveTextContent(
      `Titer at harvest · Value at an event · Missing · ${message}`
    );
  });

  it('shows the metric and scalar value for a growth-rate analysis', async () => {
    listRuns.mockResolvedValue(
      runsResponse([
        analysisRun({
          results: [
            {
              id: 'growth-result',
              analysis_run_id: 'analysis-1',
              result_type: 'growth_rate',
              created_at: '2026-08-10T09:00:00Z',
              measurement_type_id: null,
              variable_code: null,
              variable_display_name: 'Dry Cell Weight',
              scalar_outputs: { value: 0, unit: '1/h' },
              series_outputs: null,
              window_outputs: null,
              warnings: null,
            },
          ],
        }),
      ])
    );
    await renderTab();

    const history = await screen.findByTestId('analysis-run-history');
    expect(history).toHaveTextContent('Dry Cell Weight · Growth rate · 0 1/h');
    expect(history).toHaveTextContent('quality good, suspect');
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

    await renderTab();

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
    await renderTab();

    const trigger = await screen.findByRole('button', { name: '2 warnings' });
    expect(screen.queryByText('Biomass units differ.')).not.toBeInTheDocument();
    await userEvent.click(trigger);
    expect(await screen.findByText('Biomass units differ.')).toBeInTheDocument();
    expect(screen.getByText('growth_rate has too few points.')).toBeInTheDocument();
  });

  it('reports a failed history read instead of claiming the run has no analysis runs', async () => {
    listRuns.mockRejectedValueOnce(new APIError(500, 'Server Error'));
    await renderTab();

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
    await renderTab();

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
    await renderTab();

    const pages = await screen.findByRole('navigation', { name: 'Analysis run pages' });
    await userEvent.click(within(pages).getByRole('button', { name: 'Next' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Back to the first page' }));

    expect(
      await within(
        await screen.findByRole('navigation', { name: 'Analysis run pages' })
      ).findByText('Page 1 of 2')
    ).toBeInTheDocument();
  });

  it('pages the analysis history by offset while keeping the latest closure cards', async () => {
    const firstPage = [
      studyClosure('Carbon recovery', { closure: carbonLedger }),
      ...Array.from({ length: 19 }, (_, index) => analysisRun({ id: `analysis-${index + 1}` })),
    ];
    const laterPage = studyClosure('Another response', { closure: carbonLedger });
    listRuns.mockImplementation(async (params) =>
      params?.offset === 20
        ? { ...runsResponse([laterPage]), total: 21, offset: 20 }
        : { ...runsResponse(firstPage), total: 21, has_more: true }
    );
    await renderTab();

    const pages = await screen.findByRole('navigation', { name: 'Analysis run pages' });
    const card = screen.getByRole('region', { name: /Carbon recovery/ });
    expect(within(pages).getByText('Page 1 of 2')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('analysis-run-history')).getAllByRole('listitem')
    ).toHaveLength(20);
    await userEvent.click(within(pages).getByRole('button', { name: 'Next' }));

    expect(await within(pages).findByText('Page 2 of 2')).toBeInTheDocument();
    expect(listRuns).toHaveBeenLastCalledWith({
      run_id: runId,
      limit: 20,
      offset: 20,
      group_responses: true,
    });
    expect(
      within(screen.getByTestId('analysis-run-history')).getAllByRole('listitem')
    ).toHaveLength(1);
    expect(card).toBeVisible();
    expect(within(card).getByText('0.9833 mol/mol')).toBeVisible();
    expect(screen.queryByRole('region', { name: /Another response/ })).not.toBeInTheDocument();
  });
});
