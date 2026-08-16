import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { markerSymbolFor, showMarkers } from './run-time-series-layout';

export interface RunTimeSeriesSeries {
  name: string;
  type: 'line';
  data: [number, number | null][];
  smooth: boolean;
  showSymbol: boolean;
  symbol: string;
  yAxisIndex: number;
  itemStyle: { color: string };
  emphasis: { focus: 'series' };
  connectNulls: boolean;
}

export interface RunAssayScatterSeries {
  name: string;
  type: 'scatter';
  data: [number, number][];
  symbolSize: number;
  yAxisIndex: number;
  itemStyle: { color: string };
  emphasis: { focus: 'series' };
}

export type RunChartSeries = RunTimeSeriesSeries | RunAssayScatterSeries;

export interface RunAssayOverlay {
  results: AssayResultRead[];
  samples: SampleRead[];
}

interface SeriesPlacement {
  /** Index into `layout.axes`, which is also the ECharts `yAxisIndex`. */
  axisIndex: number;
  /** Position among the variables on that axis, which drives the marker cycle. */
  seriesIndex: number;
}

/**
 * A variable no axis mentions falls back to the first axis.
 *
 * Still unreachable with the stored layouts of #465: `reconcile`
 * (`features/runs/hooks/use-plot-layout.ts`) puts every variable the run
 * delivers on an axis, and hidden ones are filtered out before this is called.
 * It goes live only for a producer that can drop a visible variable from every
 * axis, where the alternative to a possibly-wrong scale is not plotting it.
 */
function placementOf(layout: PlotLayout, variableName: string): SeriesPlacement {
  const axisIndex = layout.axes.findIndex((axis) => axis.variables.includes(variableName));
  if (axisIndex === -1) return { axisIndex: 0, seriesIndex: 0 };

  return { axisIndex, seriesIndex: layout.axes[axisIndex].variables.indexOf(variableName) };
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
  layout: PlotLayout,
  overlay: RunAssayOverlay
): RunAssayScatterSeries[] {
  const sampleTimeById = new Map<string, number>();
  for (const sample of overlay.samples) {
    if (sample.sample_time_hours != null) {
      sampleTimeById.set(sample.id, sample.sample_time_hours);
    }
  }

  const hidden = new Set(layout.hidden);
  const series: RunAssayScatterSeries[] = [];
  data.variables.forEach((variable, i) => {
    if (hidden.has(variable.variable_name)) return;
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
      // The overlay only means anything read against its own variable's scale.
      yAxisIndex: placementOf(layout, variable.variable_name).axisIndex,
      itemStyle: { color: colors[i % colors.length] },
      emphasis: { focus: 'series' },
    });
  });

  return series;
}

export function buildRunTimeSeriesSeries(
  data: RunDataResponse,
  colors: string[],
  layout: PlotLayout,
  overlay?: RunAssayOverlay
): RunChartSeries[] {
  const hidden = new Set(layout.hidden);
  const lineSeries: RunTimeSeriesSeries[] = [];

  data.variables.forEach((variable, i) => {
    if (hidden.has(variable.variable_name)) return;
    const { axisIndex, seriesIndex } = placementOf(layout, variable.variable_name);
    const nonNullCount = variable.values.reduce<number>(
      (count, value) => (value == null ? count : count + 1),
      0
    );

    lineSeries.push({
      name: variable.unit
        ? `${variable.variable_display_name} (${variable.unit})`
        : variable.variable_display_name,
      type: 'line' as const,
      data: variable.times.map((time, idx) => [time, variable.values[idx]]),
      smooth: true,
      // Legacy `add_trace_with_mode`: dense series drop their markers so the
      // line stays legible.
      showSymbol: showMarkers(nonNullCount),
      symbol: markerSymbolFor(axisIndex, seriesIndex),
      yAxisIndex: axisIndex,
      itemStyle: { color: colors[i % colors.length] },
      emphasis: { focus: 'series' as const },
      connectNulls: false,
    });
  });

  if (!overlay) return lineSeries;
  return [...lineSeries, ...buildRunAssayScatterSeries(data, colors, layout, overlay)];
}
