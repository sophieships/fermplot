import { expect, it } from 'vitest';
import { comparisonResponseFixture } from '@/__tests__/fixtures/run';
import { titerByMethod } from '@/__tests__/fixtures/treatment-comparison';
import { cohortHoverRows, cohortUnitNote } from '../lib/compare-cohort';
import { overlayChoiceLabels, overlayMetricChoices } from '../lib/compare-overlay-option';
import { cohortTreatments, treatmentEventBands, treatmentPanels } from '../lib/compare-treatments';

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
    t_quantiles: { 3: 4.30265272975 },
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
  expect(rowAt(-0.9)).toMatchObject({ value: 4.1, pointNote: '± 0.40 · mean ± 1 SD, n = 3 of 3' });
  expect(rowAt(-1.1).nearby).toBe(false);
  expect(rowAt(2)).toMatchObject({ value: null, pointNote: 'n = 0 of 3' });
  expect(rowAt(4)).toMatchObject({ value: 5, pointNote: 'n = 1 of 3' });

  for (const [spread, note] of [
    ['ci', '3.11 to 5.09 · 95% CI'],
    ['range', '3.70 to 4.50 · range'],
  ] as const) {
    const [panel] = treatmentPanels(
      { comparison, metricCodes: ['glucose'], runIds, units: 'strict' },
      cohortTreatments(comparison),
      spread
    );
    expect(cohortHoverRows(panel, 0, (entry) => entry.seriesName)[0].pointNote).toBe(
      `${note}, n = 3 of 3`
    );
  }
});

it('names the treatment excluded from the majority unit panel', () => {
  const treatments = [
    { id: 'low', label: 'pH 6', run_ids: ['a', 'b'] },
    { id: 'high', label: 'pH 7', run_ids: ['c'] },
  ];
  const comparison = comparisonResponseFixture({
    treatments: treatments.map((treatment) => ({
      ...treatment,
      kind: 'planned',
      factor_values: [],
    })),
    treatment_grids: treatments.map(({ id }, index) => ({
      panel_id: id,
      panel: {
        metric_code: 'titer',
        metric_id: 'titer',
        metric_version: 1,
        unit_id: null,
        unit_symbol: index === 0 ? 'g/L' : 'mg/L',
        method: null,
        basis: null,
        source_kind: 'timeseries',
        frame: 'run_relative',
      },
      times: [0],
    })),
    treatment_series: treatments.map(({ id, run_ids }) => ({
      panel_id: id,
      treatment_id: id,
      run_ids,
      excluded_runs: [],
      n: [run_ids.length],
      mean: [4.1],
      sd: [null],
      min: [null],
      max: [null],
    })),
  });
  const [panel] = treatmentPanels(
    { comparison, metricCodes: ['titer'], runIds: ['a', 'b', 'c'], units: 'strict' },
    cohortTreatments(comparison)
  );
  expect(panel.series.map(({ seriesName }) => seriesName)).toEqual(['pH 6']);
  expect(cohortUnitNote(panel, 'strict')).toBe(
    '1 series excluded from this axis: pH 7 reports mg/L'
  );
});

function titerPanels(
  comparison: ReturnType<typeof titerByMethod>,
  units: 'strict' | 'warn' = 'warn'
) {
  return treatmentPanels(
    {
      comparison,
      metricCodes: ['product_concentration'],
      runIds: comparison.request.run_ids,
      units,
    },
    cohortTreatments(comparison)
  );
}

it.each([
  [
    'nothing when they share both',
    'warn',
    [{ method: 'HPLC' }, { method: 'HPLC', frame: 'anchor_relative' }],
    ['Product Concentration', 'Product Concentration'],
  ],
  [
    'the basis',
    'warn',
    [
      { method: 'HPLC', basis: 'broth' },
      { method: 'HPLC', basis: 'supernatant' },
    ],
    ['Product Concentration · HPLC · broth', 'Product Concentration · HPLC · supernatant'],
  ],
  [
    'nothing when the other method is off screen',
    'strict',
    [{ method: 'HPLC' }, { method: 'ELISA', unit_symbol: 'mg/L' }],
    ['Product Concentration'],
  ],
] as const)('tells the charts of a metric apart by %s', (_, units, identities, names) => {
  const comparison = titerByMethod(identities.length);
  comparison.treatment_grids!.forEach(({ panel }, index) =>
    Object.assign(panel, identities[index])
  );
  expect(titerPanels(comparison, units).map(({ name }) => name)).toEqual(names);
});

it('keeps the unit in the overlay choices of a metric measured by two methods', () => {
  const comparison = titerByMethod(2);
  comparison.metrics[0].variable_display_name = 'Product Concentration';
  comparison.treatment_grids![1].panel.unit_symbol = 'mg/L';
  const panels = titerPanels(comparison);
  expect(overlayChoiceLabels(overlayMetricChoices(panels, panels))).toEqual([
    'Product Concentration · probe 1 (g/L)',
    'Product Concentration · probe 2 (mg/L)',
  ]);
});

it('marks only the aligned event of a grouped chart, at hour 0 inside the window', () => {
  const comparison = titerByMethod(1);
  expect(treatmentEventBands(titerPanels(comparison), [-5, 5])).toEqual([]);
  comparison.treatment_grids![0].panel.frame = 'anchor_relative';
  comparison.event_alignment = {
    rule: 'event_kind_occurrence',
    event_kind: 'feed_start',
    occurrence: 'first',
    label: 'Feed start',
    anchors: [],
  };
  const aligned = titerPanels(comparison);
  expect(treatmentEventBands(aligned, [-5, 5])).toEqual([
    { label: 'Feed start', from: 0, to: 0, everyRun: true },
  ]);
  expect(treatmentEventBands(aligned, [1, 5])).toEqual([]);
});
