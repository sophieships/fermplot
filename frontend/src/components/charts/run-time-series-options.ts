import { baseSeries, gapAwareSeries, GAP_SPAN_ALPHA } from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import { formatMetricLabel } from '@/lib/units';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { markerSymbolFor, seriesColorFor, showMarkers } from './run-time-series-layout';

export interface RunTimeSeriesSeries {
  name: string;
  type: 'line';
  data: [number, number | null][];
  smooth: false;
  showSymbol: boolean;
  symbol: string;
  yAxisIndex: number;
  itemStyle: { color: string };
  emphasis: { focus: 'series' };
  connectNulls: false;
  markArea?: {
    silent: true;
    data: [{ xAxis: number; itemStyle: { color: string } }, { xAxis: number }][];
  };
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
  axisIndex: number;
  seriesIndex: number;
}

/** A variable no axis mentions falls back to axis 0. */
function placementOf(layout: PlotLayout, variableName: string): SeriesPlacement {
  const axisIndex = layout.axes.findIndex((axis) => axis.variables.includes(variableName));
  if (axisIndex === -1) return { axisIndex: 0, seriesIndex: 0 };

  return { axisIndex, seriesIndex: layout.axes[axisIndex].variables.indexOf(variableName) };
}

export function hasRunTimeSeriesPoints(data: RunDataResponse): boolean {
  return data.variables.some((variable) => variable.times.length > 0);
}

/** Scatter series for assay results matching a plotted variable; other analytes stay in the assay table. */
export function buildRunAssayScatterSeries(
  data: RunDataResponse,
  theme: ChartTheme,
  layout: PlotLayout,
  overlay: RunAssayOverlay
): RunAssayScatterSeries[] {
  const originMs = data.origin_ts_utc ? Date.parse(data.origin_ts_utc) : Number.NaN;
  const sampleTimeById = new Map<string, number>();
  for (const sample of overlay.samples) {
    if (sample.sample_time_hours != null) {
      sampleTimeById.set(sample.id, sample.sample_time_hours);
    } else if (sample.sample_ts_utc && Number.isFinite(originMs)) {
      const at = Date.parse(sample.sample_ts_utc);
      if (Number.isFinite(at)) sampleTimeById.set(sample.id, (at - originMs) / 3_600_000);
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
      yAxisIndex: placementOf(layout, variable.variable_name).axisIndex,
      itemStyle: { color: seriesColorFor(i, theme) },
      emphasis: { focus: 'series' },
    });
  });

  return series;
}

export function buildRunTimeSeriesSeries(
  data: RunDataResponse,
  theme: ChartTheme,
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
    const presentation = gapAwareSeries(
      variable.times.map((time, idx) => [time, variable.values[idx]]),
      variable.gap_after
    );

    lineSeries.push({
      ...baseSeries(),
      name: formatMetricLabel(variable.variable_display_name, variable.unit),
      type: 'line' as const,
      data: presentation.points,
      showSymbol: showMarkers(nonNullCount),
      symbol: markerSymbolFor(axisIndex, seriesIndex),
      yAxisIndex: axisIndex,
      itemStyle: { color: seriesColorFor(i, theme) },
      emphasis: { focus: 'series' as const },
      ...(presentation.gapSpans.length > 0
        ? {
            markArea: {
              silent: true as const,
              data: presentation.gapSpans.map((gap) => [
                {
                  xAxis: gap.from,
                  itemStyle: {
                    color: withAlpha(theme.mutedForeground, GAP_SPAN_ALPHA),
                  },
                },
                { xAxis: gap.to },
              ]),
            },
          }
        : {}),
    });
  });

  if (!overlay) return lineSeries;
  return [...lineSeries, ...buildRunAssayScatterSeries(data, theme, layout, overlay)];
}
