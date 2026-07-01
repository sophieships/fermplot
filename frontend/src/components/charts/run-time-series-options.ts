import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';

export interface RunTimeSeriesSeries {
  name: string;
  type: 'line';
  data: [number, number | null][];
  smooth: boolean;
  showSymbol: boolean;
  itemStyle: { color: string };
  emphasis: { focus: 'series' };
  connectNulls: boolean;
}

export interface RunAssayScatterSeries {
  name: string;
  type: 'scatter';
  data: [number, number][];
  symbolSize: number;
  itemStyle: { color: string };
  emphasis: { focus: 'series' };
}

export type RunChartSeries = RunTimeSeriesSeries | RunAssayScatterSeries;

export interface RunAssayOverlay {
  results: AssayResultRead[];
  samples: SampleRead[];
}

export function hasRunTimeSeriesPoints(data: RunDataResponse): boolean {
  return data.variables.some((variable) => variable.times.length > 0);
}

/**
 * Build scatter series for offline assay results whose metric matches a
 * continuous variable in the run's time-series data. Non-matching analytes are
 * intentionally excluded here so they surface only in the assay table.
 */
export function buildRunAssayScatterSeries(
  data: RunDataResponse,
  colors: string[],
  overlay: RunAssayOverlay
): RunAssayScatterSeries[] {
  const sampleTimeById = new Map<string, number>();
  for (const sample of overlay.samples) {
    if (sample.sample_time_hours != null) {
      sampleTimeById.set(sample.id, sample.sample_time_hours);
    }
  }

  const series: RunAssayScatterSeries[] = [];
  data.variables.forEach((variable, i) => {
    const points: [number, number][] = [];
    for (const result of overlay.results) {
      if (result.metric_code !== variable.variable_name) continue;
      if (result.value_numeric == null) continue;
      const time = sampleTimeById.get(result.sample_id);
      if (time == null) continue;
      points.push([time, result.value_numeric]);
    }
    if (points.length === 0) return;
    points.sort((a, b) => a[0] - b[0]);
    series.push({
      name: `${variable.variable_display_name} (assay)`,
      type: 'scatter',
      data: points,
      symbolSize: 10,
      itemStyle: { color: colors[i % colors.length] },
      emphasis: { focus: 'series' },
    });
  });

  return series;
}

export function buildRunTimeSeriesSeries(
  data: RunDataResponse,
  colors: string[],
  overlay?: RunAssayOverlay
): RunChartSeries[] {
  const lineSeries: RunTimeSeriesSeries[] = data.variables.map((variable, i) => ({
    name: variable.unit
      ? `${variable.variable_display_name} (${variable.unit})`
      : variable.variable_display_name,
    type: 'line' as const,
    data: variable.times.map((time, idx) => [time, variable.values[idx]]),
    smooth: true,
    showSymbol: false,
    itemStyle: { color: colors[i % colors.length] },
    emphasis: { focus: 'series' as const },
    connectNulls: false,
  }));

  if (!overlay) return lineSeries;
  return [...lineSeries, ...buildRunAssayScatterSeries(data, colors, overlay)];
}
