import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it, vi } from 'vitest';

vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="metric-panel-chart" />,
}));

import { showPanelCursor } from '../metric-panel-chart';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  PANEL_CHART_HEIGHT_PX,
  PANEL_WIDTH,
} from '../metric-panel-option';
import { TEST_CHART_THEME } from './fixtures/chart-theme';

// SVG: happy-dom cannot paint a 2d context.
echarts.use([SVGRenderer]);

function input(overrides: Partial<MetricPanelInput>): MetricPanelInput {
  return {
    metricName: 'Acidity (pH)',
    unit: null,
    points: [],
    assayPoints: [],
    flaggedPoints: [],
    events: [],
    productionBand: null,
    xDomain: [0, 48],
    plotWidthPx: PANEL_WIDTH,
    xMode: 'relative',
    clockOriginMs: null,
    slot: 0,
    theme: TEST_CHART_THEME,
    ...overrides,
  };
}

describe('showPanelCursor', () => {
  it('draws one cursor time on every linked panel, whatever each panel sampled (#1267)', () => {
    const charts = [
      input({
        points: [
          [0, 7],
          [23, 6.9],
          [48, 6.8],
        ],
      }),
      input({ assayPoints: [{ hours: 12, value: 0.1, quality: 'good' }] }),
      input({ assayPoints: [{ hours: 36, value: 0.4, quality: 'good' }] }),
    ].map((panelInput) => {
      const chart = echarts.init(document.createElement('div'), undefined, {
        renderer: 'svg',
        width: PANEL_WIDTH,
        height: PANEL_CHART_HEIGHT_PX,
      });
      chart.setOption(buildMetricPanelOption(panelInput));
      chart.group = 'linked-1267';
      return chart;
    });
    echarts.connect('linked-1267');
    const pointer = (chart: echarts.ECharts) =>
      (chart.getOption().xAxis as { axisPointer: { value?: number; status?: string } }[])[0]
        .axisPointer;
    try {
      for (const chart of charts) showPanelCursor(chart, 24);
      expect(charts.map((chart) => pointer(chart))).toEqual(
        Array(3).fill(expect.objectContaining({ value: 24, status: 'show' }))
      );

      for (const chart of charts) showPanelCursor(chart, null);
      expect(charts.map((chart) => pointer(chart).status)).toEqual(['hide', 'hide', 'hide']);
    } finally {
      echarts.disconnect('linked-1267');
      for (const chart of charts) chart.dispose();
    }
  });
});
