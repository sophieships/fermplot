import { render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { comparisonResponseFixture } from '@/__tests__/fixtures/run';
import { TreatmentSummaryTable } from '../components/treatment-summary-table';
import { cohortTreatments, treatmentPanels } from '../lib/compare-treatments';

it('shows a row per treatment, with spread and counts for the contributing runs', () => {
  const missing = { n: 0, mean: null, sd: null, min: null, max: null };
  const singleton = { ...missing, n: 1, mean: 5 };
  const full = { n: 3, mean: 4.1, sd: 0.4, min: 3.7, max: 4.5 };
  const subset = { n: 2, mean: 4, sd: 0.1, min: 3.92, max: 4.08 };
  const comparison = comparisonResponseFixture({
    treatments: [
      {
        id: 'a',
        label: 'Setpoint A',
        kind: 'planned',
        factor_values: [],
        run_ids: ['1', '2', '3'],
      },
      { id: 'b', label: 'Setpoint B', kind: 'planned', factor_values: [], run_ids: ['4'] },
    ],
    treatment_grids: [
      {
        panel_id: 'titer',
        panel: {
          metric_code: 'titer',
          metric_id: 'titer-id',
          metric_version: 1,
          unit_id: null,
          unit_symbol: 'g/L',
          method: null,
          basis: null,
          source_kind: 'timeseries',
          frame: 'run_relative',
        },
        times: [0],
      },
    ],
    treatment_series: [
      {
        panel_id: 'titer',
        treatment_id: 'a',
        run_ids: ['1', '2', '3'],
        excluded_runs: [],
        n: [3],
        mean: [4.1],
        sd: [0.4],
        min: [3.7],
        max: [4.5],
      },
    ],
    treatment_summaries: [
      { panel_id: 'titer', treatment_id: 'a', last: full, min: full, max: full, mean: full },
      {
        panel_id: 'titer',
        treatment_id: 'b',
        last: singleton,
        min: singleton,
        max: singleton,
        mean: singleton,
      },
    ],
    at_time_results: [
      {
        ...subset,
        treatment_id: 'a',
        metric_code: 'titer',
        requested_hours: 8,
        unit: 'g/L',
        excluded_runs: [{ run_id: '3', reason: 'no_value' }],
      },
      {
        ...missing,
        treatment_id: 'b',
        metric_code: 'titer',
        requested_hours: 8,
        unit: null,
        excluded_runs: [{ run_id: '4', reason: 'out_of_tolerance' }],
      },
    ],
    t_quantiles: { 2: 12.7062047364, 3: 4.30265272975 },
  });
  const metrics = [{ code: 'titer', name: 'Titer', unit: 'g/L' }];
  const panels = treatmentPanels(
    { comparison, metricCodes: ['titer'], runIds: ['1', '2', '3', '4'], units: 'strict' },
    cohortTreatments(comparison)
  );
  render(
    <TreatmentSummaryTable
      comparison={comparison}
      panels={panels}
      metrics={metrics}
      columns={[
        { metricCode: 'titer', aggregation: 'last' },
        { metricCode: 'titer', aggregation: 'at_t', atHours: 8 },
      ]}
      onColumnsChange={vi.fn()}
      spread="ci"
    />
  );

  expect(screen.getByRole('columnheader', { name: 'Titer at 8 h' })).toBeVisible();
  const [countA, finalA, atA] = within(
    screen.getByRole('row', { name: /Setpoint A/ })
  ).getAllByRole('cell');
  expect(countA).toHaveTextContent(/^3$/);
  expect(finalA).toHaveTextContent(/^4.103.11 to 5.09 · 95% CI$/);
  expect(atA).toHaveTextContent(/4.00 g\/L.*3.10 to 4.90 · 95% CI · n = 2/);
  const [countB, finalB, atB] = within(
    screen.getByRole('row', { name: /Setpoint B/ })
  ).getAllByRole('cell');
  expect(countB).toHaveTextContent(/^1$/);
  expect(finalB).toHaveTextContent(/^5.00$/);
  expect(atB).toHaveTextContent(/--.*n = 0/);
});
