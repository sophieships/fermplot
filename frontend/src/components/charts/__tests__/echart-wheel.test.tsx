import { fireEvent, render, waitFor } from '@testing-library/react';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it, vi } from 'vitest';
import '../run-time-series-chart';
import type { DataZoomEvent } from '../chart-window';
import { EChart } from '../echart';
import { buildMetricPanelOption } from '../metric-panel-option';
import { buildRunTimeSeriesOption } from '../run-time-series-option';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { twoRunTiterChart } from './fixtures/metric-panel-chart';
import { singleUnitRun } from './fixtures/synthetic-runs';

echarts.use([SVGRenderer]);

function wheel(shiftKey: boolean) {
  // happy-dom omits the mouse fields and makes cancelBubble read-only, which breaks zrender.
  const event = new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: -120 });
  Object.defineProperty(event, 'cancelBubble', { writable: true, value: false });
  return Object.assign(event, {
    shiftKey,
    offsetX: 320,
    offsetY: 140,
  });
}

it.each([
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
    option: buildMetricPanelOption({ ...twoRunTiterChart(), theme: TEST_CHART_THEME }),
  },
])(
  'leaves plain wheel scrolling to the browser and zooms on Shift+wheel in a $chart',
  async ({ option }) => {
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
    expect(fireEvent(plot, wheel(false))).toBe(true);
    expect(zoom).not.toHaveBeenCalled();
    expect(fireEvent(plot, wheel(true))).toBe(false);
    const [{ batch }] = zoom.mock.calls[0];
    expect(batch?.[0].start).toBeGreaterThan(0);
    expect(batch?.[0].end).toBeLessThan(100);
  }
);
