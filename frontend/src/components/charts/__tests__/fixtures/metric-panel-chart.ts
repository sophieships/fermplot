import type { MetricPanelProps } from '../../metric-panel-chart';

export function twoRunTiterChart(
  overrides: Partial<MetricPanelProps['chart']> = {}
): MetricPanelProps['chart'] {
  return {
    metricName: 'Titer',
    unit: 'g/L',
    flaggedPoints: [],
    events: [],
    productionBand: null,
    xDomain: [0, 48],
    xMode: 'relative',
    clockOriginMs: null,
    series: [
      {
        key: 'a',
        name: 'Run A',
        slot: 0,
        points: [
          [0, 1],
          [12, 2],
        ],
        gapSpans: [],
        flaggedPoints: [],
      },
      {
        key: 'b',
        name: 'Run B',
        slot: 1,
        points: [
          [0, 2],
          [12, 3],
        ],
        gapSpans: [],
        flaggedPoints: [],
      },
    ],
    ...overrides,
  };
}
