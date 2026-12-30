import { render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { comparisonResponseFixture } from '@/__tests__/fixtures/run';
import { MetricHoverCard } from '@/components/charts/metric-hover-card';
import { CohortTableSheet } from '../components/cohort-table-sheet';
import { TreatmentSummaryTable } from '../components/treatment-summary-table';
import { cohortHoverRows } from '../lib/compare-cohort';
import { cohortTreatments, treatmentPanels } from '../lib/compare-treatments';
import type { TreatmentSpread } from '../lib/treatment-statistics';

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
    event_alignment: {
      rule: 'event_kind_occurrence',
      event_kind: 'feed_start',
      occurrence: 'first',
      label: 'Batch end or feed start',
      anchors: [],
    },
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

  expect(screen.getByRole('columnheader', { name: 'Titer 8 h after feed start' })).toBeVisible();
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

type Summary = { mean: number; sd: number; min: number; max: number };

function renderSummary(
  summaries: readonly (readonly [string, Summary])[],
  spread: TreatmentSpread
) {
  const comparison = comparisonResponseFixture({
    treatments: summaries.map(([id]) => ({
      id,
      label: `Setpoint ${id}`,
      kind: 'planned',
      factor_values: [],
      run_ids: [`${id}1`, `${id}2`],
    })),
    treatment_summaries: summaries.map(([treatment_id, summary]) => {
      const statistics = { n: 2, ...summary };
      return {
        panel_id: 'titer',
        treatment_id,
        last: statistics,
        min: statistics,
        max: statistics,
        mean: statistics,
      };
    }),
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
    treatment_series: summaries.map(([treatment_id, { mean, sd, min, max }]) => ({
      panel_id: 'titer',
      treatment_id,
      run_ids: [`${treatment_id}1`, `${treatment_id}2`],
      excluded_runs: [],
      n: [2],
      mean: [mean],
      sd: [sd],
      min: [min],
      max: [max],
    })),
    t_quantiles: { 2: 12.7062047364 },
  });
  const panels = treatmentPanels(
    {
      comparison,
      metricCodes: ['titer'],
      runIds: summaries.flatMap(([id]) => [`${id}1`, `${id}2`]),
      units: 'strict',
    },
    cohortTreatments(comparison),
    spread
  );
  render(
    <TreatmentSummaryTable
      comparison={comparison}
      panels={panels}
      metrics={[{ code: 'titer', name: 'Titer', unit: 'g/L' }]}
      columns={[{ metricCode: 'titer', aggregation: 'last' }]}
      onColumnsChange={vi.fn()}
      spread={spread}
    />
  );
  const cells = summaries.map(
    ([id]) =>
      within(screen.getByRole('row', { name: new RegExp(`Setpoint ${id}`) })).getAllByRole(
        'cell'
      )[1]
  );
  return { cells, panel: panels[0] };
}

it('prints at most four figures of a treatment mean and never a decimal it rounded away', () => {
  const { cells } = renderSummary(
    [
      ['a', { mean: 123.456, sd: 1.26, min: 122.5, max: 124.4 }],
      ['b', { mean: 1234.567, sd: 12.346, min: 1225.8, max: 1243.3 }],
      ['c', { mean: 7.12473, sd: 0.0456, min: 7.09, max: 7.16 }],
      ['d', { mean: 999.96, sd: 0, min: 999.96, max: 999.96 }],
    ],
    'sd'
  );
  expect(cells.map((cell) => cell.textContent)).toEqual([
    '123.5± 1.26 · mean ± 1 SD',
    '1235± 12.35 · mean ± 1 SD',
    '7.12± 0.05 · mean ± 1 SD',
    '1000± 0.00 · mean ± 1 SD',
  ]);
  expect(
    cells.map((cell) => cell.querySelector('[data-blank]')?.getAttribute('data-blank'))
  ).toEqual(['0', '.00', undefined, '.00']);
});

it('prints the mean of equal readings as those readings', () => {
  const { cells } = renderSummary([['a', { mean: 0.1 + 0.2, sd: 0, min: 0.3, max: 0.3 }]], 'range');
  expect(cells[0]).toHaveTextContent(/^0\.300\.30 to 0\.30 · range$/);
});

it.each([
  ['range', { mean: 7.12465, sd: 0.00035, min: 7.1244, max: 7.1249 }, '7.1246', '7.1244 to 7.1249'],
  ['ci', { mean: 7.12465, sd: 0.00001, min: 7.12, max: 7.13 }, '7.12465', '7.12456 to 7.12474'],
  ['range', { mean: 4.1, sd: 0.4, min: 3.7, max: 4.5 }, '4.10', '3.70 to 4.50'],
  [
    'range',
    { mean: -7.12465, sd: 0.00035, min: -7.1249, max: -7.1244 },
    '-7.1246',
    '-7.1249 to -7.1244',
  ],
] as const)(
  'prints a treatment mean inside its %s in the table, the hover card and the data sheet',
  (spread, summary, mean, interval) => {
    const { cells, panel } = renderSummary([['a', summary]], spread);
    const label = spread === 'ci' ? '95% CI' : 'range';
    expect(cells[0]).toHaveTextContent(new RegExp(`^${mean}${interval} · ${label}$`));

    const hover = cohortHoverRows(panel, 0, (entry) => entry.seriesName);
    render(
      <MetricHoverCard
        hours={0}
        clockOriginMs={null}
        rows={hover}
        slotColor={() => 'red'}
        anchor={{ x: 0, y: 0 }}
      />
    );
    const shown = String(Number(mean));
    expect(screen.getByTestId(`hover-row-value-${hover[0].code}`)).toHaveTextContent(
      new RegExp(`^${shown} g/L$`)
    );
    expect(hover[0].pointNote).toBe(`${interval} · ${label}, n = 2 runs`);

    render(
      <CohortTableSheet
        panel={panel}
        xMode="relative"
        clockOriginMs={null}
        spread={spread}
        onOpenChange={vi.fn()}
      />
    );
    expect(
      within(screen.getByRole('dialog')).getByRole('row', {
        name: new RegExp(`Setpoint a 2 ${shown} ${interval} · ${label}`),
      })
    ).toBeVisible();
  }
);
