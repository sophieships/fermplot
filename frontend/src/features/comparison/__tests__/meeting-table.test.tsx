import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createRef } from 'react';
import { expect, it, vi } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { balanceResult } from '@/__tests__/fixtures/response';
import { renderApp } from '@/__tests__/test-app';
import type { QuantityRead } from '@/lib/api/endpoints/runs';
import type { SeriesDescriptor } from '@/lib/series-identity';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import { CohortSummaryTable } from '../components/cohort-summary-table';
import type { MeetingSheet } from '../lib/compare-summary';
import { cohortSample, runAPanel } from './cohort-panel-fixtures';
import { assaySeries } from './compare-assay-fixtures';
import { RUN_A, runSummary } from './compare-view-fixtures';

it('ranks one full-precision column and copies selected rows with their own sources and times', async () => {
  const user = userEvent.setup();
  const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
  vi.stubGlobal('ClipboardItem', undefined);
  const metric = { code: 'titer', name: 'Product', unit: 'g/L' };
  const runs = ['A', 'B', 'C', 'D'].map((name, slot) => ({
    name,
    id: name,
    slot,
    dash: 0,
    condition: null,
  }));
  const panels = runs.slice(0, 3).map(({ id }, i) => {
    const panel = runAPanel(metric, [cohortSample({ hours: 0, value: 1 })], [0, 100]);
    const series = panel.series[0];
    series.runId = id;
    if (i !== 1 && series.descriptor) series.descriptor.acquisition.source_kind = 'assay';
    const value = i === 1 ? 91.66 : 3.346;
    series.summary = {
      min: 1,
      max: value,
      mean: 2,
      last: value,
      last_tie_count: 1,
      first_hours: 0,
      last_hours: i === 1 ? 64 : 48,
    };
    panel.name = i === 1 ? 'Product · probe' : 'Product · assay';
    panel.code = id;
    return panel;
  });
  const meeting = createRef<() => MeetingSheet>();
  render(
    <CohortSummaryTable
      meetingRef={meeting}
      cohort={runs}
      runsById={new Map()}
      missing={[
        {
          run_id: 'D',
          variable_name: 'titer',
          descriptor: null,
          reason: 'no_numeric_measurements',
        },
      ]}
      panels={panels}
      metricOptions={[metric]}
      plottedMetrics={[metric]}
      columns={[{ metricCode: 'titer', aggregation: 'last' }]}
      onColumnsChange={vi.fn()}
      slotColor={() => '#000'}
      seriesCounts={new Map(runs.slice(0, 3).map((r) => [JSON.stringify([r.id, 'titer']), 1]))}
      failedRunIds={new Set()}
    />
  );
  const sort = screen.getByRole('button', { name: 'Final Product (g/L)' });
  await user.click(sort);
  const rows = screen.getAllByRole('row').slice(1);
  expect(rows[0]).toHaveTextContent('Rank 1');
  expect(rows[0]).toHaveTextContent('Mixed sources · Probe · 64 h');
  expect(rows[1]).toHaveTextContent('Rank 2 · 2 tied');
  expect(rows[1]).toHaveTextContent('Mixed sources · Assay · 48 h');
  expect(rows[3]).toHaveTextContent('Unranked · No numeric measurements');
  await user.click(within(rows[0]).getByRole('checkbox'));
  await user.click(within(rows[1]).getByRole('checkbox'));
  await user.click(screen.getByRole('button', { name: 'Copy selected (2)' }));
  await waitFor(() => expect(writeText).toHaveBeenCalled());
  const copied = writeText.mock.calls[0][0].split('\r\n');
  expect(copied).toHaveLength(3);
  expect(meeting.current?.().run_ids).toEqual(['B', 'A', 'C', 'D']);
  expect(meeting.current?.().rows[1][2]).toBe(3.346);
  expect(copied[1]).toContain('91.66\tg/L\tMixed sources · Probe\t64 h');
  expect(copied[2]).toContain('3.346\tg/L\tMixed sources · Assay\t48 h');
  await user.click(sort);
  expect(screen.getAllByRole('row')[1]).toHaveTextContent('Rank 1 · 2 tied');
  expect(screen.getAllByRole('row')[3]).toHaveTextContent('Rank 3');
  vi.unstubAllGlobals();
  writeText.mockRestore();
});

function renderReadings(descriptors: SeriesDescriptor[]) {
  const metric = { code: 'titer', name: 'Product', unit: 'g/L' };
  const runs = descriptors.map(({ acquisition: { run_id: id } }, slot) => ({
    id,
    name: id,
    slot,
    dash: 0,
    condition: null,
  }));
  const panels = descriptors.map((descriptor) => {
    const panel = runAPanel(
      metric,
      [cohortSample({ hours: 5 }), cohortSample({ hours: 24 })],
      [0, 10]
    );
    const series = panel.series[0];
    series.runId = descriptor.acquisition.run_id;
    series.acquisitionId = descriptor.acquisition.id;
    series.descriptor = descriptor;
    series.summary = { min: 1, max: 1, mean: 1, last: 1, last_hours: 24, last_tie_count: 1 };
    return panel;
  });
  const meeting = createRef<() => MeetingSheet>();
  render(
    <CohortSummaryTable
      meetingRef={meeting}
      cohort={runs}
      runsById={new Map()}
      panels={panels}
      metricOptions={[metric]}
      plottedMetrics={[metric]}
      columns={[
        { metricCode: 'titer', aggregation: 'last' },
        { metricCode: 'titer', aggregation: 'at_t', atHours: 5 },
      ]}
      atTimeResults={descriptors.map(({ acquisition }) => ({
        run_id: acquisition.run_id,
        metric_code: 'titer',
        requested_hours: 5,
        observation_hours: 5,
        distance_hours: 0,
        tie_count: 1,
        acquisition_id: acquisition.id,
        series_count: 1,
        unit: 'g/L',
        value: 1,
        reason: null,
      }))}
      onColumnsChange={vi.fn()}
      slotColor={() => '#000'}
      seriesCounts={new Map(runs.map((r) => [JSON.stringify([r.id, 'titer']), 1]))}
      failedRunIds={new Set()}
    />
  );
  return meeting.current!().rows;
}

it.each([
  { method: 'ELISA', basis: 'broth' },
  { method: 'HPLC', basis: 'supernatant' },
])('marks a different assay method or basis as mixed ($method, $basis)', ({ method, basis }) => {
  const rows = renderReadings([
    { ...assaySeries('A').descriptor, method: 'HPLC', basis: 'broth' },
    { ...assaySeries('B').descriptor, method, basis },
  ]);
  expect(screen.getAllByRole('row')[1]).toHaveTextContent(
    'Mixed sources · Assay · HPLC · broth · 24 h'
  );
  expect(rows[1][7]).toBe(`Mixed sources · Assay · ${method} · ${basis}`);
});

it('labels only independent file clocks for final and requested-time readings', () => {
  const rows = renderReadings(
    ['declared', 'derived'].map((kind) => {
      const descriptor = fixtureDescriptor(kind);
      descriptor.acquisition.native_origin = {
        kind: 'source_relative',
        schema_version: 1,
        data_source_id: kind,
      };
      descriptor.view.run_origin_kind = kind;
      return descriptor;
    })
  );
  expect(rows.map((row) => [row[4], row[8]])).toEqual([
    ['24 h', '5 h'],
    ['24 h on file clock', '5 h on file clock'],
  ]);
});

it('loads published calculations only on request and preserves their source and window', async () => {
  const user = userEvent.setup();
  const api = stubApiFetch();
  const run = runSummary(RUN_A, 'A');
  const spec: QuantityRead['spec'] = {
    schema_version: 2,
    inputs: {
      concentration: {
        metric_id: 'titer',
        source_kind: 'assay_results',
        assay_method: null,
        acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
      },
    },
    selection: {
      window: { kind: 'all' },
      quality: ['good'],
      missing_policy: 'no_result_with_reason',
    },
    calculation: {
      method: 'volumetric_productivity:v1',
      product_matrix: 'broth',
      parameters: { variant: 'culture_average', max_bracket_gap_hours: 5 },
    },
  };
  api.on('get', '/api/runs/{run_id}/quantities', [
    {
      id: 'rate',
      name: 'Productivity',
      spec,
      job_id: 'job',
      selection: null,
      state: 'succeeded',
      failure: null,
      published: {
        analysis_run_id: 'analysis',
        analysis_result_id: 'result',
        manifest_id: 'manifest',
        computed_at: '2026-01-01T00:00:00Z',
        stale_reasons: [],
        value: {
          spec,
          inputs: {},
          convention_version: 1,
          doubling_time_hours: null,
          interval: null,
          result: balanceResult({
            method: 'volumetric_productivity:v1',
            value: 0.125,
            run_id: run.id,
            unit: 'g/(L·h)',
            basis: null,
            actual_start_hours: 4,
            actual_end_hours: 28,
          }),
        },
      },
    },
  ]);
  api.on('get', '/api/runs/{run_id}/scale', {
    data_revision: run.data_revision,
    catalog_fingerprint: 'a'.repeat(64),
    vessel_id: 'tank',
    vessel_name: 'Tank',
    window: { start_hours: 2, end_hours: 8 },
    reading_count: 5,
    points: [],
    suggested: null,
    has_channels: true,
    means: [
      {
        metric: 'tip_speed',
        label: 'Tip speed',
        unit: 'm/s',
        value: 3.125,
        reason: null,
        repair: null,
        readings: 4,
        skipped: 1,
      },
      {
        metric: 'power_per_volume',
        label: 'Power per volume',
        unit: 'W/L',
        value: null,
        reason: 'No working volume',
        repair: 'volume',
        readings: 0,
        skipped: 5,
      },
    ],
    assumptions: ['Water density'],
    warning: 'Low Reynolds number',
  });
  await renderApp(
    <CohortSummaryTable
      cohort={[{ id: run.id, name: run.name, slot: 0, dash: 0, condition: null }]}
      runsById={new Map([[run.id, run]])}
      catalog={'a'.repeat(64)}
      comparisonRuns={[run]}
      panels={[]}
      metricOptions={[]}
      plottedMetrics={[]}
      columns={[]}
      onColumnsChange={vi.fn()}
      slotColor={() => '#000'}
      seriesCounts={new Map()}
      failedRunIds={new Set()}
    />
  );
  expect(api.requestsTo('get', '/api/runs/{run_id}/quantities')).toHaveLength(0);
  await user.click(screen.getByRole('button', { name: 'Calculated columns' }));
  await user.click(await screen.findByRole('checkbox', { name: /Productivity/ }));
  expect(screen.getByRole('cell', { name: /Calculated/ })).toHaveTextContent('g/(L·h)');
  expect(screen.getByText(/Calculated · Assay · 4–28 h/)).toBeVisible();
  await user.click(screen.getByRole('checkbox', { name: /Tip speed/ }));
  await user.click(screen.getByRole('checkbox', { name: /Power per volume/ }));
  expect(screen.getByText(/Calculated · Probe · 2–8 h/)).toBeVisible();
  expect(screen.getByText('No working volume')).toBeVisible();
  await user.click(screen.getByText('Scale assumptions'));
  expect(
    screen.getByText(/4 readings · 1 skipped · Water density · Low Reynolds number/)
  ).toBeVisible();
  expect(api.requestsTo('get', '/api/runs/{run_id}/scale')).toHaveLength(1);
});

it('copies literal HTML cells for slides and preserves signed numbers for spreadsheets', async () => {
  userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, 'write').mockResolvedValue(undefined);
  vi.stubGlobal(
    'ClipboardItem',
    class {
      constructor(readonly items: Record<string, Blob>) {}
      async getType(type: string) {
        return this.items[type];
      }
    }
  );
  try {
    const { copyMeeting } = await import('../lib/meeting-copy');
    await copyMeeting({ run_ids: ['a'], headers: ['Run', 'Change'], rows: [['=A<B', -2.7351]] });
    const item = write.mock.calls[0][0][0];
    expect(await (await item.getType('text/html')).text()).toContain(
      "<td>'=A&lt;B</td><td>-2.7351</td>"
    );
    expect(await (await item.getType('text/plain')).text()).toContain("'=A<B\t-2.7351");
  } finally {
    vi.unstubAllGlobals();
    write.mockRestore();
  }
});
