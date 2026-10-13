import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';

type ChartSeries = LineSeriesOption | ScatterSeriesOption;

export function seriesOf(
  option: { series?: unknown },
  { internal = true }: { internal?: boolean } = {}
): ChartSeries[] {
  if (!Array.isArray(option.series)) throw new Error('expected an array of series');
  const series = option.series as ChartSeries[];
  if (internal) return series;
  return series.filter((entry) => !String(entry.name ?? '').startsWith('__fermplot'));
}
