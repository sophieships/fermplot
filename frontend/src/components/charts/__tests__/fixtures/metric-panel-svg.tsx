import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { vi } from 'vitest';

// Mocked: happy-dom cannot paint a canvas. The panel import is only for its echarts.use().
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="metric-panel-chart" />,
}));

import '../../metric-panel-chart';
import { eventLabelWidthPx } from '../../event-label-placement';
import {
  type MetricPanelInput,
  type MetricPanelOption,
  PANEL_WIDTH,
} from '../../metric-panel-option';
import { PANEL_CHART_HEIGHT_PX } from '../../panel-style';
import { TEST_CHART_THEME } from './chart-theme';

// SVG: happy-dom cannot paint a 2d context. echarts.use() is process-wide, so these
// assertions only hold while vitest gives this file its own module registry.
echarts.use([SVGRenderer]);

export function metricPanelInput(overrides: Partial<MetricPanelInput> = {}): MetricPanelInput {
  return {
    metricName: 'Acidity (pH)',
    unit: null,
    points: [
      [0, 7.05],
      [12, 6.98],
      [24, null],
      [36, 6.9],
      [48, 6.88],
    ],
    assayPoints: [],
    flaggedPoints: [],
    events: [
      { hours: 0, label: 'Inoculation' },
      { hours: 8, label: 'Feed start' },
    ],
    productionBand: { from: 12, to: 48 },
    xDomain: [0, 48],
    xMode: 'relative',
    clockOriginMs: Date.UTC(2026, 7, 17, 2, 0, 0),
    slot: 0,
    theme: TEST_CHART_THEME,
    ...overrides,
  };
}

export function renderMetricPanelSvg(
  option: MetricPanelOption,
  width = PANEL_WIDTH,
  zoom?: [number, number]
): string {
  const container = document.createElement('div');
  const chart = echarts.init(container, undefined, {
    renderer: 'svg',
    width,
    height: PANEL_CHART_HEIGHT_PX,
  });
  try {
    chart.setOption(option);
    if (zoom) {
      chart.dispatchAction(
        { type: 'dataZoom', startValue: zoom[0], endValue: zoom[1] },
        { flush: true }
      );
    }
    return container.innerHTML;
  } finally {
    chart.dispose();
  }
}

export function renderedTexts(svg: string): string[] {
  return [...svg.matchAll(/<text[^>]*>([^<]+)</g)].map((match) => match[1]);
}

// A rule is a vertical path in the event colour; a leader is the slanted one that joins a
// slid label to the top of its rule.
export function eventGeometry(svg: string) {
  const paths = [
    ...svg.matchAll(
      new RegExp(
        `<path d="M(-?[\\d.]+) (-?[\\d.]+)L(-?[\\d.]+) (-?[\\d.]+)"[^>]*stroke="${TEST_CHART_THEME.event}"`,
        'g'
      )
    ),
  ].map((match) => match.slice(1, 5).map(Number));
  const rules = paths
    .filter(([x1, , x2]) => x1 === x2)
    .map(([x, y1, , y2]) => ({ x, top: Math.min(y1, y2) }));
  const leaders = paths.filter(([x1, , x2]) => x1 !== x2).map(([from, , to]) => ({ from, to }));
  const labels = [
    ...svg.matchAll(
      new RegExp(
        `<text[^>]*x="(-?[\\d.]+)" y="(-?[\\d.]+)" fill="${TEST_CHART_THEME.event}"[^>]*>([^<]+)<`,
        'g'
      )
    ),
  ]
    .map((match) => {
      const left = Number(match[1]);
      return {
        text: match[3],
        baseline: Number(match[2]),
        left,
        right: left + eventLabelWidthPx(match[3], TEST_CHART_THEME.sans),
      };
    })
    .sort((a, b) => a.left - b.left);
  return { rules, leaders, labels };
}

export type EventGeometry = ReturnType<typeof eventGeometry>;
