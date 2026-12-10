import { expect, it } from 'vitest';
import { comparisonResponseFixture } from '@/__tests__/fixtures/run';
import { cohortHoverRows } from '../lib/compare-cohort';
import { cohortTreatments, treatmentPanels } from '../lib/compare-treatments';

it('plots treatment means and gaps on the assay grid with a count at each point', () => {
  const treatments = Array.from({ length: 9 }, (_, index) => ({
    id: `treatment-${index}`,
    label: `Setpoint ${index}`,
    kind: 'planned' as const,
    factor_values: [],
    run_ids: [`run-${index}-a`, `run-${index}-b`, `run-${index}-c`],
  }));
  const runIds = treatments.flatMap(({ run_ids }) => run_ids);
  const comparison = comparisonResponseFixture({
    treatments,
    treatment_grids: [
      {
        panel_id: 'glucose',
        panel: {
          metric_code: 'glucose',
          metric_id: 'glucose',
          metric_version: 1,
          unit_id: null,
          unit_symbol: 'g/L',
          method: null,
          basis: null,
          source_kind: 'assay',
          frame: 'run_relative',
        },
        times: [0, 2, 4],
      },
    ],
    treatment_series: treatments.map(({ id, run_ids }) => ({
      panel_id: 'glucose',
      treatment_id: id,
      run_ids,
      excluded_runs: [],
      n: [3, 0, 1],
      mean: [4.1, null, 5],
      sd: [0.4, null, null],
      min: [3.7, null, null],
      max: [4.5, null, null],
    })),
  });

  const [panel] = treatmentPanels(
    { comparison, metricCodes: ['glucose'], runIds, units: 'strict' },
    cohortTreatments(comparison)
  );
  expect(panel.offline).toBe(false);
  expect(panel.series[0]).toMatchObject({
    runId: 'treatment-0',
    slot: 0,
    dash: 0,
    points: [
      [0, 4.1],
      [2, null],
      [4, 5],
    ],
  });
  expect(panel.series[8]).toMatchObject({ runId: 'treatment-8', slot: 0, dash: 1 });
  const rowAt = (hours: number) => cohortHoverRows(panel, hours, (entry) => entry.seriesName)[0];
  expect(rowAt(-0.9).pointNote).toBe('4.10 · mean of 3 runs');
  expect(rowAt(-1.1).nearby).toBe(false);
  expect(rowAt(2).value).toBeNull();
  expect(rowAt(4).pointNote).toBe('5.00 · mean of 1 run');
});
