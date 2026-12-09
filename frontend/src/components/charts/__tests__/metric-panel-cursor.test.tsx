import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it, vi } from 'vitest';

vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="metric-panel-chart" />,
}));

import { formatElapsedHours } from '@/lib/format-measurement';
import '../metric-panel-chart';
import { showChartCursor } from '../chart-cursor';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  nearestPlottedHours,
  PANEL_CHART_HEIGHT_PX,
  PANEL_WIDTH,
  panelCursorLabel,
  zonedClockLabel,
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
    xMode: 'relative',
    clockOriginMs: null,
    slot: 0,
    theme: TEST_CHART_THEME,
    ...overrides,
  };
}

describe('showChartCursor', () => {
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
      for (const chart of charts) showChartCursor(chart, 24, PANEL_CHART_HEIGHT_PX / 2);
      expect(charts.map((chart) => pointer(chart))).toEqual(
        Array(3).fill(expect.objectContaining({ value: 24, status: 'show' }))
      );

      for (const chart of charts) showChartCursor(chart, null, PANEL_CHART_HEIGHT_PX / 2);
      expect(charts.map((chart) => pointer(chart).status)).toEqual(['hide', 'hide', 'hide']);
    } finally {
      echarts.disconnect('linked-1267');
      for (const chart of charts) chart.dispose();
    }
  });
});

describe('zonedClockLabel', () => {
  it('ends the wall-clock time with the zone it is read in', () => {
    expect(
      zonedClockLabel(26, Date.UTC(2026, 0, 1, 7), {
        timeZone: 'America/Los_Angeles',
      })
    ).toBe('2 Jan, 01:00 GMT-8');
  });
});

describe('nearestPlottedHours (#1267)', () => {
  it('snaps to the nearest drawn reading or assay and skips gaps', () => {
    const panel = input({
      points: [
        [0, 7],
        [10, null],
        [20, 6.9],
      ],
      assayPoints: [{ hours: 13, value: 6.95, quality: 'good' }],
    });

    expect([9, 11, 17, 40].map((hours) => nearestPlottedHours(panel, hours, [0, 48]))).toEqual([
      13, 13, 20, 20,
    ]);
  });

  it('ignores readings outside the visible window', () => {
    const panel = input({
      points: [
        [0, 7],
        [10, 6.9],
        [20, 6.8],
        [30, 6.7],
      ],
    });

    expect(nearestPlottedHours(panel, 12.5, [12, 24])).toBe(20);
    expect(nearestPlottedHours(panel, 25, [24, 26])).toBe(25);
  });

  it('keeps the pointer time on a panel that plots nothing', () => {
    expect(nearestPlottedHours(input({ points: [] }), 7.25, [0, 48])).toBe(7.25);
  });
});

describe('panelCursorLabel (#894)', () => {
  it('reads the cursor time to the decimal the hover card shows', () => {
    expect(panelCursorLabel(16.47, 'relative', null)).toBe(formatElapsedHours(16.47));
    expect(panelCursorLabel(16.47, 'relative', null)).toBe('16.5 h');
  });

  it('puts the same time in the crosshair badge as in the card header', () => {
    const badge = (
      buildMetricPanelOption(input({})).xAxis as unknown as {
        axisPointer: { label: { formatter: (params: { value: number }) => string } };
      }
    ).axisPointer.label.formatter({ value: 16.47 });

    expect(badge).toBe(formatElapsedHours(16.47));
  });
});
