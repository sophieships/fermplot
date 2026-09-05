import { baseSeries, gapAwareSeries, GAP_SPAN_ALPHA } from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import { sampleElapsedHours } from '@/lib/sample-elapsed-hours';
import { formatMetricLabel } from '@/lib/units';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse, RunDataVariable } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import {
  FLAGGED_MARKER_SERIES_ID,
  type FlaggedMarkerSeries,
  type FlaggedPoint,
  flaggedPointSeries,
} from './flagged-markers';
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

export type RunChartSeries =
  | RunTimeSeriesSeries
  | RunAssayScatterSeries
  | RunFlaggedScatterSeries;

/** The assay overlay: one filled series per variable, plus a hollow one per flagged quality. */
export type RunAssayChartSeries = RunAssayScatterSeries | RunFlaggedScatterSeries;

/** A hollow quality marker annotates a curve rather than being one, so the legend omits it. */
export function isFlaggedScatterSeries(entry: RunChartSeries): entry is RunFlaggedScatterSeries {
  return 'id' in entry && entry.id.startsWith(FLAGGED_MARKER_SERIES_ID);
}

/** A hollow marker series; it is not a curve, so it stays out of the legend. */
export type RunFlaggedScatterSeries = FlaggedMarkerSeries & { yAxisIndex: number };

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

/**
 * Scatter series for assay results matching a plotted variable; other analytes stay in the
 * assay table. A non-good result gets the same hollow marker a flagged curve point does:
 * drawn filled it is handed over as ordinary data (`docs/contracts/run-data.md`).
 */
export function buildRunAssayScatterSeries(
  data: RunDataResponse,
  theme: ChartTheme,
  layout: PlotLayout,
  overlay: RunAssayOverlay
): RunAssayChartSeries[] {
  const originMs = data.origin_ts_utc ? Date.parse(data.origin_ts_utc) : null;
  const sampleTimeById = sampleElapsedHours(overlay.samples, originMs);

  const hidden = new Set(layout.hidden);
  const series: RunAssayChartSeries[] = [];
  data.variables.forEach((variable, i) => {
    if (hidden.has(variable.variable_name)) return;
    const good: [number, number][] = [];
    const flagged: FlaggedPoint[] = [];
    for (const result of overlay.results) {
      if (result.metric_code !== variable.variable_name) continue;
      if (result.value_numeric == null) continue;
      const time = sampleTimeById.get(result.sample_id);
      if (time == null) continue;
      if (result.quality === 'good') good.push([time, result.value_numeric]);
      else flagged.push({ hours: time, value: result.value_numeric, quality: result.quality });
    }
    const name = `${variable.variable_display_name} (assay)`;
    const color = seriesColorFor(i, theme);
    const axisIndex = placementOf(layout, variable.variable_name).axisIndex;
    good.sort((a, b) => a[0] - b[0]);
    flagged.sort((a, b) => a.hours - b.hours);
    if (good.length > 0) {
      series.push({
        name,
        type: 'scatter',
        data: good,
        symbolSize: 10,
        yAxisIndex: axisIndex,
        itemStyle: { color },
        emphasis: { focus: 'series' },
      });
    }
    series.push(
      ...flaggedPointSeries(name, flagged, color).map((entry) => ({
        ...entry,
        yAxisIndex: axisIndex,
      }))
    );
  });

  return series;
}

function flaggedPointsOf(variable: RunDataVariable): FlaggedPoint[] {
  return variable.times.flatMap((hours, index) => {
    const value = variable.values[index];
    const quality = variable.qualities[index];
    return value == null || quality === 'good' ? [] : [{ hours, value, quality }];
  });
}

/** Hollow markers for the retained points whose stored quality is not `good`. */
export function buildRunFlaggedScatterSeries(
  data: RunDataResponse,
  theme: ChartTheme,
  layout: PlotLayout
): RunFlaggedScatterSeries[] {
  const hidden = new Set(layout.hidden);
  return data.variables.flatMap((variable, index) => {
    if (hidden.has(variable.variable_name)) return [];
    return flaggedPointSeries(
      formatMetricLabel(variable.variable_display_name, variable.unit),
      flaggedPointsOf(variable),
      seriesColorFor(index, theme)
    ).map((series) => ({
      ...series,
      yAxisIndex: placementOf(layout, variable.variable_name).axisIndex,
    }));
  });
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
