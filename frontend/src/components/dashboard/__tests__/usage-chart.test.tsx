import type { LineSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { buildUsageChartOption } from '../usage-chart';

// happy-dom has no canvas 2d context; SVG builds the same model headlessly.
echarts.use([SVGRenderer]);

const MISSING_MODULE = /is used but not imported|Unknown series/;

const charts: echarts.ECharts[] = [];

afterEach(() => {
  for (const chart of charts.splice(0)) chart.dispose();
  vi.restoreAllMocks();
});

function renderOption(isDark: boolean): HTMLElement {
  const errors: string[] = [];
  const spy = vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => {
    errors.push(args.join(' '));
  });

  const container = document.createElement('div');
  document.body.appendChild(container);
  const chart = echarts.init(container, undefined, { renderer: 'svg', width: 600, height: 350 });
  charts.push(chart);
  chart.setOption(buildUsageChartOption(isDark));
  spy.mockRestore();

  // ECharts only reports each missing module once per process, so this has to be
  // asserted on every render or whichever test runs second sees nothing.
  expect(errors.filter((message) => MISSING_MODULE.test(message))).toEqual([]);
  return container;
}

describe('UsageChart ECharts registration', () => {
  // An unregistered series still reaches the model, it just never draws, so the
  // rendered markup -- not the option -- is what proves the module is installed.
  it.each([false, true])('draws every series the option declares (isDark=%s)', (isDark) => {
    const container = renderOption(isDark);
    const series = buildUsageChartOption(isDark).series as LineSeriesOption[];

    for (const entry of series) {
      expect(container.innerHTML).toContain(entry.itemStyle?.color);
    }
  });

  it('installs every component the option configures', () => {
    const container = renderOption(false);
    const option = echarts.getInstanceByDom(container)?.getOption() as
      | Record<string, unknown[]>
      | undefined;

    expect(option?.grid).toHaveLength(1);
    expect(option?.tooltip).toHaveLength(1);
  });
});

describe('UsageChart option', () => {
  it('draws two stacked smooth area series in the brand colours', () => {
    const series = buildUsageChartOption(false).series as LineSeriesOption[];

    expect(series.map((entry) => entry.name)).toEqual(['Runs', 'Uploads']);
    expect(series.map((entry) => entry.itemStyle?.color)).toEqual(['#3b82f6', '#10b981']);
    for (const entry of series) {
      expect(entry.type).toBe('line');
      expect(entry.stack).toBe('Total');
      expect(entry.smooth).toBe(true);
      expect(entry.areaStyle?.opacity).toBe(0.2);
    }
  });

  it('triggers the tooltip on the axis rather than per series', () => {
    expect(buildUsageChartOption(false).tooltip).toEqual({ trigger: 'axis' });
  });

  it('inverts axis and split colours between themes', () => {
    const light = buildUsageChartOption(false);
    const dark = buildUsageChartOption(true);

    expect(light.xAxis).toMatchObject({ axisLine: { lineStyle: { color: '#333' } } });
    expect(dark.xAxis).toMatchObject({ axisLine: { lineStyle: { color: '#ccc' } } });
    expect(light.yAxis).toMatchObject({ splitLine: { lineStyle: { color: '#eee' } } });
    expect(dark.yAxis).toMatchObject({ splitLine: { lineStyle: { color: '#333' } } });
  });
});
