import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { CohortTableSheet } from '../components/cohort-table-sheet';
import { TreatmentSummaryTable } from '../components/treatment-summary-table';
import { treatmentSeriesCsv, treatmentSummaryCsv } from '../lib/compare-export';
import type { CompareColumn } from '../lib/compare-summary';
import { cohortTreatments, treatmentPanels } from '../lib/compare-treatments';
import { treatmentSummaryColumns } from '../lib/treatment-summary';
import { treatmentCohort } from './compare-view-fixtures';

const COLUMNS: CompareColumn[] = [
  { metricCode: 'product_concentration', aggregation: 'last' },
  { metricCode: 'glucose', aggregation: 'last' },
  { metricCode: 'glucose', aggregation: 'max' },
  { metricCode: 'glucose', aggregation: 'at_t', atHours: 8 },
];
const METRICS = [
  { code: 'product_concentration', name: 'Product Concentration', unit: 'g/L' },
  { code: 'glucose', name: 'Glucose', unit: 'g/L' },
];

/**
 * Setpoint 1 has no glucose acquisition for its third run, and its second run ends before the
 * last glucose time. Setpoint 2 is the complete control.
 */
function cohort() {
  const { grouped: comparison } = treatmentCohort([3, 2], { withAssay: true });
  comparison.runs.forEach((run, index) => {
    run.name = index === 2 ? '=Run, "3"' : `Run ${index + 1}`;
  });
  const [first, second, absent] = comparison.treatments![0].run_ids;
  const glucose = comparison.treatment_series!.filter(({ panel_id }) => panel_id === 'glucose');
  Object.assign(glucose[0], {
    run_ids: [first, second],
    n: [2, 1],
    sd: [0.4, null],
    min: [3.7, null],
    max: [4.5, null],
  });
  Object.assign(glucose[1], {
    run_ids: comparison.treatments![1].run_ids,
    excluded_runs: [],
    n: [2, 2],
    sd: [0.4, 0.4],
    min: [4.7, 5.6],
    max: [5.5, 6.4],
  });
  const pair = { n: 2, mean: 5, sd: 1, min: 4, max: 6 };
  comparison.treatment_summaries = comparison.treatment_series!.map(
    ({ panel_id, treatment_id, run_ids }) => {
      const statistics = { ...pair, n: run_ids.length };
      return {
        panel_id,
        treatment_id,
        last: statistics,
        min: statistics,
        max: statistics,
        mean: statistics,
      };
    }
  );
  const atTime = { metric_code: 'glucose', requested_hours: 8, unit: 'g/L' };
  comparison.at_time_results = [
    {
      ...atTime,
      treatment_id: 'setpoint-1',
      n: 1,
      mean: 4,
      sd: null,
      min: null,
      max: null,
      excluded_runs: [
        { run_id: second, reason: 'out_of_tolerance' },
        { run_id: absent, reason: 'no_value' },
      ],
    },
    { ...atTime, ...pair, treatment_id: 'setpoint-2', excluded_runs: [] },
  ];
  return { comparison, second, absent };
}

function panelsOf(comparison: ReturnType<typeof cohort>['comparison'], codes: string[]) {
  return treatmentPanels(
    { comparison, metricCodes: codes, runIds: comparison.request.run_ids, units: 'strict' },
    cohortTreatments(comparison)
  );
}

function renderSummary(codes: string[]) {
  const { comparison } = cohort();
  render(
    <TreatmentSummaryTable
      comparison={comparison}
      panels={panelsOf(comparison, codes)}
      metrics={METRICS.filter(({ code }) => codes.includes(code))}
      columns={COLUMNS.filter(({ metricCode }) => codes.includes(metricCode))}
      onColumnsChange={vi.fn()}
      spread="sd"
    />
  );
}

it('names each excluded run once per result, whole series apart from requested times', async () => {
  renderSummary(['product_concentration', 'glucose']);
  const summary = screen.getByText('2 runs excluded from some treatment results');
  expect(screen.getByText(/whole series/)).not.toBeVisible();
  await userEvent.click(summary);
  expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    'Glucose (g/L) · Setpoint 1 · whole series: =Run, "3" (No usable readings)',
    'Glucose at 8 h · Setpoint 1 · requested time: Run 2 (Nearest value too far), =Run, "3" (No usable value)',
  ]);
});

it('adds no exclusion notice when every run contributes', () => {
  renderSummary(['product_concentration']);
  expect(screen.getByRole('row', { name: /Setpoint 1/ })).toBeVisible();
  expect(screen.queryByText(/excluded/)).toBeNull();
});

it('lists exclusions for a metric that no run can plot', () => {
  const { comparison } = cohort();
  for (const line of comparison.treatment_series!) {
    if (line.panel_id !== 'glucose') continue;
    line.excluded_runs = [...line.run_ids, ...line.excluded_runs.map(({ run_id }) => run_id)].map(
      (run_id) => ({ run_id, reason: 'multiple_series' })
    );
    Object.assign(line, { run_ids: [], n: [0, 0], mean: [null, null], sd: [null, null] });
  }
  render(
    <TreatmentSummaryTable
      comparison={comparison}
      panels={panelsOf(comparison, ['glucose'])}
      metrics={METRICS.slice(1)}
      columns={[COLUMNS[1]]}
      onColumnsChange={vi.fn()}
      spread="sd"
    />
  );
  expect(screen.getByText('5 runs excluded from some treatment results')).toBeVisible();
});

it('calls runs whose series cannot be pooled incompatible without naming a cause', () => {
  const { comparison } = cohort();
  const [first, second] = comparison.treatments![1].run_ids;
  comparison.at_time_results = [
    {
      treatment_id: 'setpoint-2',
      metric_code: 'glucose',
      requested_hours: 8,
      unit: null,
      n: 0,
      mean: null,
      sd: null,
      min: null,
      max: null,
      excluded_runs: [first, second].map((run_id) => ({ run_id, reason: 'incompatible_series' })),
    },
  ];
  render(
    <TreatmentSummaryTable
      comparison={comparison}
      panels={panelsOf(comparison, ['glucose'])}
      metrics={METRICS.slice(1)}
      columns={[COLUMNS[3]]}
      onColumnsChange={vi.fn()}
      spread="sd"
    />
  );
  expect(
    screen.getByText(
      'Glucose at 8 h · Setpoint 2 · requested time: Run 4 (Incompatible series), Run 5 (Incompatible series)'
    )
  ).toBeInTheDocument();
});

it('separates a whole missing series from a gap at one time in the panel table', () => {
  const { comparison } = cohort();
  const [product, glucose] = panelsOf(comparison, ['product_concentration', 'glucose']);
  const props = { xMode: 'relative' as const, clockOriginMs: null, onOpenChange: vi.fn() };
  const { rerender } = render(<CohortTableSheet {...props} panel={glucose} />);
  const missing = () =>
    within(screen.getByRole('dialog'))
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell').at(-1)?.textContent);
  expect(screen.getByRole('columnheader', { name: 'Missing runs' })).toBeVisible();
  expect(missing()).toEqual(['1 whole series', '', '1 whole series · 1 at this time', '']);
  rerender(<CohortTableSheet {...props} panel={product} />);
  expect(screen.queryByRole('columnheader', { name: 'Missing runs' })).toBeNull();
});

function quoted(value: unknown): string {
  return `"${JSON.stringify(value).replaceAll('"', '""')}"`;
}

it('writes whole-series exclusions beside the count at each time in the series CSV', () => {
  const { comparison, absent } = cohort();
  const [, header, ...rows] = treatmentSeriesCsv(
    panelsOf(comparison, ['product_concentration', 'glucose']),
    'range'
  ).split('\n');
  expect(header).toMatch(/,coordinate_group,treatment_n,series_n,series_exclusions$/);
  const excluded = quoted([{ run_id: absent, run_name: '=Run, "3"', reason: 'no_readings' }]);
  const product = rows.filter((row) => row.includes(',product_concentration,'));
  expect(product.map((row) => row.split(',run_relative,')[1])).toEqual([
    '3,3,',
    '2,2,',
    '3,3,',
    '2,2,',
  ]);
  const glucose = rows.filter((row) => row.includes(',glucose,g/L,'));
  expect(glucose.map((row) => row.split(',run_relative,')[1])).toEqual([
    `3,2,${excluded}`,
    '2,2,',
    `3,2,${excluded}`,
    '2,2,',
  ]);
  expect(glucose[2]).toMatch(/^12,Setpoint 1,1,5,,,,,,/);
});

it('writes each summary CSV exclusion under its own scope and row', () => {
  const { comparison, second, absent } = cohort();
  const panels = panelsOf(comparison, ['product_concentration', 'glucose']);
  const [, header, ...rows] = treatmentSummaryCsv(
    comparison.treatments!,
    treatmentSummaryColumns(comparison, panels, COLUMNS, METRICS),
    'sd',
    comparison.t_quantiles
  ).split('\n');
  expect(header).toMatch(/,aggregation,treatment_n,series_exclusions,time_exclusions$/);
  const run_name = '=Run, "3"';
  const series = quoted([{ run_id: absent, run_name, reason: 'no_readings' }]);
  const time = quoted([
    { run_id: second, run_name: 'Run 2', reason: 'out_of_tolerance' },
    { run_id: absent, run_name, reason: 'no_value' },
  ]);
  expect(rows.map((row) => row.split(',g/L,')[1])).toEqual([
    'last,3,,',
    `last,3,${series},`,
    `max,3,${series},`,
    `at_t,3,,${time}`,
    'last,2,,',
    'last,2,,',
    'max,2,,',
    'at_t,2,,',
  ]);
});
