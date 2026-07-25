import { describe, expect, it } from 'vitest';
import { buildUsageChartOption, REGISTERED_OPTION_FEATURES } from '../usage-chart';

/** Top-level option keys ECharts handles without a separately installed component. */
const CORE_OPTION_KEYS = new Set([
  'series',
  'color',
  'backgroundColor',
  'darkMode',
  'textStyle',
  'animation',
]);

/** Cartesian axes are installed by GridComponent, not by installers of their own. */
const AXIS_OPTION_KEYS = new Set(['xAxis', 'yAxis']);

interface SeriesOption {
  type?: string;
  stack?: string;
  smooth?: boolean;
  itemStyle?: { color?: string };
  areaStyle?: { color?: string; opacity?: number };
}

/**
 * Feature names the option actually exercises: every series type plus every
 * top-level key that ECharts backs with an installable component.
 */
function requiredOptionFeatures(option: Record<string, unknown>): Set<string> {
  const features = new Set<string>();

  for (const key of Object.keys(option)) {
    if (CORE_OPTION_KEYS.has(key)) continue;
    features.add(AXIS_OPTION_KEYS.has(key) ? 'grid' : key);
  }

  for (const series of option.series as SeriesOption[]) {
    expect(series.type).toBeTruthy();
    features.add(series.type as string);
  }

  return features;
}

describe('UsageChart ECharts registration', () => {
  it('registers every feature the option uses', () => {
    const required = requiredOptionFeatures(buildUsageChartOption(false));
    const missing = [...required].filter((f) => !REGISTERED_OPTION_FEATURES.includes(f));

    expect(missing, `not passed to echarts.use(), so the chart renders blank: ${missing}`).toEqual(
      []
    );
  });

  it('registers nothing the option does not use', () => {
    const required = requiredOptionFeatures(buildUsageChartOption(false));
    const unused = REGISTERED_OPTION_FEATURES.filter((f) => !required.has(f));

    expect(unused, `registered but unused, needlessly enlarging the bundle: ${unused}`).toEqual([]);
  });

  it('keeps both stacked area series and their colours', () => {
    const series = buildUsageChartOption(false).series as SeriesOption[];

    expect(series).toHaveLength(2);
    expect(series.map((s) => s.itemStyle?.color)).toEqual(['#3b82f6', '#10b981']);
    for (const entry of series) {
      expect(entry.type).toBe('line');
      expect(entry.stack).toBe('Total');
      expect(entry.smooth).toBe(true);
      expect(entry.areaStyle?.opacity).toBe(0.2);
    }
  });

  it('switches axis colours with the theme', () => {
    const light = buildUsageChartOption(false) as Record<string, { axisLine?: unknown }>;
    const dark = buildUsageChartOption(true) as Record<string, { axisLine?: unknown }>;

    expect(light.xAxis.axisLine).toEqual({ lineStyle: { color: '#333' } });
    expect(dark.xAxis.axisLine).toEqual({ lineStyle: { color: '#ccc' } });
  });
});
