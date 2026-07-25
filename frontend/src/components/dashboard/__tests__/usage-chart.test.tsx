import type { LineSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { buildUsageChartOption } from '../usage-chart';

// These tests only prove anything while vitest gives each file its own module
// registry: echarts.use() is process-wide, and several other chart modules
// register supersets of what usage-chart.tsx does. Setting `isolate: false` or
// sharing a pool in vitest.config.ts would make every assertion below vacuous.
//
// SVG rather than canvas because happy-dom cannot paint a 2d context.
echarts.use([SVGRenderer]);

const charts: echarts.ECharts[] = [];
const containers: HTMLElement[] = [];

afterEach(() => {
  for (const chart of charts.splice(0)) chart.dispose();
  for (const container of containers.splice(0)) container.remove();
  vi.restoreAllMocks();
});

function newContainer(): HTMLElement {
  const container = document.createElement('div');
  document.body.appendChild(container);
  containers.push(container);
  return container;
}

/**
 * ECharts reports each missing module once per process and never resets, so the
 * first render in this file is the only one that can observe the diagnostic.
 * Every render here must go through this helper or that first one goes unchecked.
 */
function renderExpectingNoMissingModules(isDark: boolean): HTMLElement {
  const errors: string[] = [];
  const spy = vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => {
    errors.push(args.join(' '));
  });

  const container = newContainer();
  try {
    const chart = echarts.init(container, undefined, {
      renderer: 'svg',
      width: 600,
      height: 350,
    });
    charts.push(chart);
    chart.setOption({ ...buildUsageChartOption(isDark), animation: false });
  } finally {
    spy.mockRestore();
  }

  expect(errors).toEqual([]);
  return container;
}

describe('UsageChart ECharts registration', () => {
  // An unregistered series still reaches the model, it just never draws, so the
  // rendered markup -- not the option -- is what proves the module is installed.
  it.each([false, true])('draws every series the option declares (isDark=%s)', (isDark) => {
    const container = renderExpectingNoMissingModules(isDark);
    const series = buildUsageChartOption(isDark).series as LineSeriesOption[];

    for (const entry of series) {
      const color = entry.itemStyle?.color;
      expect(container.querySelectorAll(`path[stroke="${color}"]`).length).toBeGreaterThan(0);
      expect(container.querySelectorAll(`path[fill="${color}"]`).length).toBeGreaterThan(0);
    }
  });

  it('installs every component the option configures', () => {
    const container = renderExpectingNoMissingModules(false);
    const option = echarts.getInstanceByDom(container)?.getOption() as
      | Record<string, unknown[]>
      | undefined;

    expect(option?.grid).toHaveLength(1);
    expect(option?.tooltip).toHaveLength(1);
  });

  // The renderer is the one module the SVG-based tests above cannot exercise, and
  // losing it breaks the browser build at init rather than degrading the chart.
  // zrender quietly falls back to any other registered painter -- this file
  // registers SVG -- so assert the painter, not that init survived.
  it('registers the canvas renderer the browser build uses', () => {
    const chart = echarts.init(newContainer(), undefined, { width: 600, height: 350 });
    charts.push(chart);

    expect(chart.getZr().painter.type).toBe('canvas');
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
      expect(entry.areaStyle).toEqual({ color: entry.itemStyle?.color, opacity: 0.2 });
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
