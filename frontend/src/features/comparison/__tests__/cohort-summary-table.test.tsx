import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/api/endpoints/runs';
import { metricNameWithoutUnit } from '@/lib/units';
import { CohortSummaryTable } from '../components/cohort-summary-table';
import type { CompareColumn } from '../lib/compare-summary';
import { cohortSample, runAPanel } from './cohort-panel-fixtures';

function summaryCell(
  column: CompareColumn,
  header: string,
  atTimeResults?: RunComparisonResponse['at_time_results'],
  summary: RunComparisonSeries['summary'] = null
): HTMLElement {
  const metrics = [{ code: 'titer', name: 'Titer', unit: 'g/L' }];
  const panel = runAPanel(metrics[0], [cohortSample({ hours: 5, value: 99 })], [0, 99]);
  panel.series[0].summary = summary;
  render(
    <CohortSummaryTable
      cohort={[{ id: 'run-a', name: 'Run A', slot: 0, dash: 0, condition: null }]}
      runsById={new Map()}
      panels={[panel]}
      metricOptions={metrics}
      plottedMetrics={metrics}
      columns={[column]}
      onColumnsChange={vi.fn()}
      slotColor={() => '#000'}
      failedRunIds={new Set()}
      seriesCounts={new Map([[JSON.stringify(['run-a', 'titer']), 1]])}
      atTimeResults={atTimeResults}
    />
  );
  const headers = screen.getAllByRole('columnheader');
  const index = headers.findIndex((cell) => cell.textContent?.includes(header));
  const row = screen.getAllByRole('row')[1];
  return within(row).getAllByRole('cell')[index];
}

it('shows the server tie count for the final value', () => {
  const cell = summaryCell({ metricCode: 'titer', aggregation: 'last' }, 'Final Titer', undefined, {
    last: null,
    min: 1,
    max: 3,
    mean: 2,
    last_tie_count: 2,
  });

  expect(cell).toHaveTextContent(/^2 tied$/);
});

describe.each([
  { source: 'shared panel', units: ['g/L', 'g/L'] },
  { source: 'assay and channel', units: ['g/L', 'mg/L'] },
  { source: 'assay and channel', units: ['mg/L', 'g/L'] },
  { source: 'assay and channel', units: ['g/L', 'g/L'] },
] as const)('$source summary columns in $units', ({ source, units }) => {
  const VALUES = { 'g/L': 0.5, 'mg/L': 500 };
  const mixed = units[0] !== units[1];

  it.each([
    ['last', 'Final Titer'],
    ['min', 'Min Titer'],
    ['max', 'Max Titer'],
    ['mean', 'Mean Titer'],
    ['at_t', 'Titer at 5 h'],
  ] as const)('pairs each %s value with its own unit', (aggregation, heading) => {
    const metric = { code: 'titer', name: 'Titer (g/L)', unit: 'g/L' };
    const runs = units.map((unit, index) => ({ id: `run-${index}`, unit, value: VALUES[unit] }));
    const panels = runs.map(({ id, unit, value }, index) => {
      const panel = runAPanel({ ...metric, unit }, [cohortSample({ value })], [0, value]);
      const summary = { last: value, min: value, max: value, mean: value, last_tie_count: 1 };
      if (index > 0) panel.code = JSON.stringify(['titer', unit]);
      panel.name = metricNameWithoutUnit(metric.name, unit);
      if (source === 'assay and channel' && index === 0) panel.name += ' · assay';
      panel.series = [{ ...panel.series[0], runId: id, summary }];
      return panel;
    });
    render(
      <CohortSummaryTable
        cohort={runs.map(({ id }) => ({ id, name: id, slot: 0, dash: 0, condition: null }))}
        runsById={new Map()}
        panels={
          source === 'shared panel'
            ? [{ ...panels[0], series: panels.flatMap(({ series }) => series) }]
            : panels
        }
        metricOptions={[metric]}
        plottedMetrics={[metric]}
        columns={[{ metricCode: 'titer', aggregation, atHours: 5 }]}
        onColumnsChange={vi.fn()}
        slotColor={() => '#000'}
        failedRunIds={new Set()}
        seriesCounts={new Map(runs.map(({ id }) => [JSON.stringify([id, 'titer']), 1]))}
        atTimeResults={runs.map(({ id, unit, value }) => ({
          run_id: id,
          metric_code: 'titer',
          requested_hours: 5,
          series_count: 1,
          acquisition_id: null,
          unit,
          value,
          observation_hours: null,
          distance_hours: null,
          tie_count: 1,
          reason: null,
        }))}
      />
    );

    const headers = screen.getAllByRole('columnheader').map((cell) => cell.textContent);
    expect(headers.at(-1)).toBe(mixed ? heading : `${heading} (g/L)`);
    const cells = screen
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell').at(-1)?.textContent);
    expect(cells).toEqual(
      units.map((unit) => (mixed ? `${VALUES[unit]} ${unit}` : `${VALUES[unit]}`))
    );
  });
});

const AT_5: CompareColumn = { metricCode: 'titer', aggregation: 'at_t', atHours: 5 };
describe('cohort summary value at t', () => {
  it.each([
    {
      value: 3,
      observation_hours: 4.123611111,
      distance_hours: 0.876388889,
      tie_count: 1,
      reason: null,
      label: /^3(\.0+)?$/,
      details: ['Nearest 4.12 h', 'Distance 0.88 h'],
    },
    {
      value: null,
      observation_hours: 1,
      distance_hours: 4,
      tie_count: 1,
      reason: 'out_of_tolerance' as const,
      label: 'Nearest value too far',
      details: ['Nearest 1.00 h', 'Distance 4.00 h'],
    },
    {
      value: null,
      observation_hours: 2,
      distance_hours: 3,
      tie_count: 2,
      reason: 'tie' as const,
      label: '2 tied',
      details: ['Distance 3.00 h'],
    },
  ])('shows $label with the nearest time or tie distance', ({ label, details, ...result }) => {
    const cell = summaryCell(AT_5, 'Titer at 5 h', [
      {
        run_id: 'run-a',
        metric_code: 'titer',
        requested_hours: 5,
        series_count: 1,
        acquisition_id: null,
        unit: 'g/L',
        ...result,
      },
    ]);

    expect(within(cell).getByText(label, { exact: true })).toBeVisible();
    for (const detail of details) expect(within(cell).getByText(detail)).toBeVisible();
    if (result.tie_count > 1) expect(within(cell).queryByText(/Nearest/)).toBeNull();
  });

  it.each([
    ['missing_anchor', 1, 'No anchor event'],
    ['missing_absolute_timestamps', 1, 'No timestamp'],
    ['missing_relative_time', 1, 'No elapsed time'],
    ['no_value', 0, 'No usable value'],
    ['multiple_series', 3, '3 series · withheld'],
  ] as const)('explains an empty cell with reason %s in words', (reason, series_count, words) => {
    const cell = summaryCell(AT_5, 'Titer at 5 h', [
      {
        run_id: 'run-a',
        metric_code: 'titer',
        requested_hours: 5,
        series_count,
        acquisition_id: null,
        unit: null,
        value: null,
        observation_hours: null,
        distance_hours: null,
        tie_count: 0,
        reason,
      },
    ]);

    expect(cell.textContent).toBe(words);
  });
});
