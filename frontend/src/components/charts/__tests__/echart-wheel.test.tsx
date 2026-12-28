import { fireEvent, render, waitFor } from '@testing-library/react';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it, vi } from 'vitest';
import '../run-time-series-chart';
import type { DataZoomEvent } from '../chart-window';
import { EChart } from '../echart';
import { buildMetricPanelOption, type MetricPanelInput } from '../metric-panel-option';
import { buildRunTimeSeriesOption } from '../run-time-series-option';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { singleUnitRun } from './fixtures/synthetic-runs';

echarts.use([SVGRenderer]);

const twoRunPanel: MetricPanelInput = {
  metricName: 'Titer',
  unit: 'g/L',
  flaggedPoints: [],
  events: [],
  productionBand: null,
  xDomain: [0, 48],
  xMode: 'relative',
  clockOriginMs: null,
  theme: TEST_CHART_THEME,
  series: ['Run A', 'Run B'].map((name, slot) => ({
    key: name,
    name,
    slot,
    points: [
      [0, slot + 1],
      [12, slot + 2],
    ],
    gapSpans: [],
    flaggedPoints: [],
  })),
};

function wheel(modifiers: Pick<WheelEventInit, 'shiftKey' | 'ctrlKey'> = {}) {
  // happy-dom omits the mouse fields and makes cancelBubble read-only, which breaks zrender.
  const event = new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: -120 });
  Object.defineProperty(event, 'cancelBubble', { writable: true, value: false });
  return Object.assign(event, {
    ...modifiers,
    offsetX: 320,
    offsetY: 140,
  });
}

describe.each([
  {
    chart: 'Run Data overlay',
    option: buildRunTimeSeriesOption(
      singleUnitRun,
      defaultAxisAssignment(singleUnitRun.variables),
      {
        width: 640,
        theme: TEST_CHART_THEME,
      }
    ),
  },
  {
    chart: 'multi-run panel',
    option: buildMetricPanelOption(twoRunPanel),
  },
])('$chart', ({ option }) => {
  it.each([
    ['Shift+wheel', { shiftKey: true }],
    ['trackpad pinch', { ctrlKey: true }],
  ] as const)(
    'leaves plain wheel scrolling to the browser and zooms on %s',
    async (_, modifiers) => {
      const ready = vi.fn();
      const zoom = vi.fn<(event: DataZoomEvent) => void>();
      const { container } = render(
        <EChart
          echarts={echarts}
          opts={{ renderer: 'svg', width: 640, height: 300 }}
          option={option}
          onChartReady={ready}
          onEvents={{ datazoom: zoom }}
        />
      );
      await waitFor(() => expect(ready).toHaveBeenCalled());
      const plot = container.querySelector('svg')!;
      expect(fireEvent(plot, wheel())).toBe(true);
      expect(zoom).not.toHaveBeenCalled();
      expect(fireEvent(plot, wheel(modifiers))).toBe(false);
      const [{ batch }] = zoom.mock.calls[0];
      expect(batch?.[0].start).toBeGreaterThan(0);
      expect(batch?.[0].end).toBeLessThan(100);
    }
  );
});
