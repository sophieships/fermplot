import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { inTurn, type Reply, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import { ANALYSIS_RUNS, analysisPage } from '@/features/runs/__tests__/run-detail-page';
import { AnalysisTab } from '../analysis-tab';
import { analysisRun, carbonLedger, studyClosure } from './analysis-tab-fixtures';
import { fixtureSuggestedGrowth, SUGGESTION_RUN_ID as runId } from './growth-suggestion-fixtures';

type Page = ReturnType<typeof analysisPage>;

function serve(reply: Reply<Page> = analysisPage()) {
  const api = stubApiFetch();
  api.on('get', ANALYSIS_RUNS, reply);
  api.on('get', '/api/runs/{run_id}/growth-suggestion', fixtureSuggestedGrowth());
  return api;
}

const renderAnalysis = () =>
  renderApp(<AnalysisTab runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} />);

function renderTab(reply?: Reply<Page>) {
  serve(reply);
  return renderAnalysis();
}

describe('AnalysisTab', () => {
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
    await renderTab(({ query }) => analysisPage(query.has('older_than') ? older : latest));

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
          scalar_outputs: { outcome: 'missing', reason: 'event_missing', value: null, unit: 'g/L' },
        },
      ],
      older_execution_count: 0,
    };
    await renderTab(({ query }) =>
      analysisPage(query.get('older_than') === newest.id ? older : newest)
    );

    const history = await screen.findByTestId('analysis-run-history');
    expect(history).toHaveTextContent('Product at harvest · Maximum · 2.86 g/L');
    expect(history).toHaveTextContent('Product concentration');
    expect(
      within(history).getByRole('link', { name: 'FP-510 methanol setpoint optimization' })
    ).toHaveAttribute('href', `/experiments/${experimentId}?tab=results`);
    expect(history).toHaveTextContent('quality good');
    expect(within(history).getAllByRole('listitem')).toHaveLength(1);
    await userEvent.click(within(history).getByRole('button', { name: '1 older execution' }));
    expect(
      await within(history).findByText(
        /Last observation · Missing · The named event was not recorded for this run/
      )
    ).toBeVisible();
  });

  it('expands the warnings an analysis run recorded', async () => {
    await renderTab(
      analysisPage(
        analysisRun({
          warnings: [
            { code: 'unit_mismatch', message: 'Biomass units differ.', detail: {} },
            { code: 'sparse_data', message: 'growth_rate has too few points.', detail: {} },
          ],
        })
      )
    );

    const trigger = await screen.findByRole('button', { name: '2 warnings' });
    expect(screen.queryByText('Biomass units differ.')).not.toBeInTheDocument();
    await userEvent.click(trigger);
    expect(await screen.findByText('Biomass units differ.')).toBeInTheDocument();
    expect(screen.getByText('growth_rate has too few points.')).toBeInTheDocument();
  });

  it('reports a failed history read instead of claiming the run has no analysis runs', async () => {
    await renderTab(inTurn(new Response('gateway', { status: 500 }), analysisPage()));

    expect(
      await screen.findByText('The server could not complete that. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByText('No analysis runs recorded yet.')).not.toBeInTheDocument();
    expect(await screen.findByTestId('growth-suggestion-result')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('No analysis runs recorded yet.')).toBeInTheDocument();
  });
});
