import { expect, it } from 'vitest';
import { controlledYSpan, expandedYDomain } from '../controlled-y-span';
import { buildMetricPanelOption, type MetricPanelInput } from '../metric-panel-option';
import { TEST_CHART_THEME } from './fixtures/chart-theme';

function panelAxis(metricName: string, unit: string, values: readonly number[]) {
  const input: MetricPanelInput = {
    metricName,
    unit,
    points: values.map((value, index) => [index, value]),
    flaggedPoints: [],
    events: [],
    productionBand: null,
    xDomain: [0, values.length - 1],
    xMode: 'relative',
    clockOriginMs: null,
    theme: TEST_CHART_THEME,
  };
  const option = buildMetricPanelOption(input);
  return option.yAxis as { min: number; max: number };
}

it.each([
  ['Acidity', 'pH', [4.96, 5.04], 4.75, 5.25],
  ['Temperature', '°C', [24.6, 25.1], 23.85, 25.85],
  ['Temperature', 'K', [297.9, 298.1], 297, 299],
  ['Temperature', 'degF', [76.9, 77.1], 75.2, 78.8],
  ['Dissolved oxygen', '%', [39, 41], 30, 50],
  ['Agitation rate', 'rpm', [495, 505], 475, 525],
] as const)('covers the centered minimum range for %s in %s', (name, unit, values, low, high) => {
  const axis = panelAxis(name, unit, values);
  expect(axis.min).toBeLessThanOrEqual(low);
  expect(axis.max).toBeGreaterThanOrEqual(high);
});

it.each([
  ['pH', 'pH', [4, 6], 4, 6.5],
  ['Temperature', '°C', [20, 31], 20, 35],
  ['Dissolved oxygen', '%', [0, 80], 0, 100],
  ['Agitation', 'rpm', [200, 600], 200, 700],
] as const)(
  'retains ordinary tick rounding for a wide %s range',
  (name, unit, values, min, max) => {
    expect(panelAxis(name, unit, values)).toMatchObject({ min, max });
  }
);

it('uses the mean of plotted agitation readings across runs, skipping gaps and out-of-window values', () => {
  const span = controlledYSpan(
    [
      {
        name: 'Agitation rate · online',
        unit: 'rpm',
        series: [
          {
            points: [
              [0, 900],
              [1, 490],
              [2, null],
              [3, 490],
            ],
          },
          { points: [[1, 510]], assayPoints: [{ hours: 3, value: 490 }] },
        ],
      },
    ],
    [1, 3]
  );
  expect(expandedYDomain([490, 510], span)).toEqual([475.25, 524.75]);
});

it('keeps saturation above zero unless a reading crosses it and leaves concentrations alone', () => {
  expect(panelAxis('Dissolved oxygen', '% air sat.', [1, 2]).min).toBe(0);
  expect(panelAxis('Dissolved oxygen', '%', [-1, 1]).min).toBeLessThanOrEqual(-1);
  expect(panelAxis('Dissolved oxygen', 'mg/L', [1, 2])).toMatchObject({ min: 1, max: 2.5 });
});
