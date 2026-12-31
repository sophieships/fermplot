import type { ScatterSeriesOption } from 'echarts/charts';
import type { RunAssayResult, RunDataResponse, RunDataVariable } from '@/lib/api/endpoints/runs';
import type { SampleRead } from '@/lib/api/endpoints/samples';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import { baseSeries, GAP_SPAN_ALPHA, gapAwareSeries, isLogDrawable } from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import { acquisitionNameSuffixes, withSuffix } from '@/lib/series-identity';
import { formatMetricLabel, metricNameWithoutUnit } from '@/lib/units';
import type { AxisId, PlotLayout } from '@/lib/validation/plot-layout.schema';
import {
  ASSAY_GOOD_MARKER_PX,
  censoredAssaySeries,
  FLAGGED_MARKER_SERIES_ID,
  type FlaggedMarkerSeries,
  type FlaggedPoint,
  flaggedAssaySeries,
  flaggedPointSeries,
} from './flagged-markers';
import { isolatedPointSeries } from './isolated-point-markers';
import type { YAxisScale } from './metric-panel-option';
import { drawnAxes, markerSymbolFor, seriesColorFor, showMarkers } from './run-time-series-layout';

export interface RunTimeSeriesSeries {
  id: string;
  name: string;
  type: 'line';
  data: [number, number | null][];
  placeholderIndices: readonly number[];
  smooth: false;
  showSymbol: boolean;
  symbol: string;
  yAxisIndex: number;
  itemStyle: { color: string };
  emphasis: { focus: 'series' };
  connectNulls: false;
  markArea?: {
    silent: true;
    label: { show: false };
    data: [{ name: string; xAxis: number; itemStyle: { color: string } }, { xAxis: number }][];
  };
}

export interface RunAssayScatterSeries {
  id: string;
  name: string;
  type: 'scatter';
  data: [number, number][];
  symbolSize: number;
  yAxisIndex: number;
  itemStyle: { color: string };
  emphasis: { focus: 'series' };
}

export type RunChartSeries = RunTimeSeriesSeries | RunAssayScatterSeries | RunFlaggedScatterSeries;

/** The assay overlay: one filled series per variable, plus a hollow one per flagged quality. */
export type RunAssayChartSeries = RunAssayScatterSeries | RunFlaggedScatterSeries;

/** A hollow quality marker annotates a curve rather than being one, so the legend omits it. */
export function isFlaggedScatterSeries(entry: RunChartSeries): entry is RunFlaggedScatterSeries {
  return 'id' in entry && entry.id.startsWith(FLAGGED_MARKER_SERIES_ID);
}

/** A hollow marker series; it is not a curve, so it stays out of the legend. */
export type RunFlaggedScatterSeries = FlaggedMarkerSeries & { yAxisIndex: number };

export interface RunAssayOverlay {
  results: RunAssayResult[];
  samples: SampleRead[];
}

export interface RunChartNames {
  /** Legend and tooltip name, by variable `series_id` or assay group `key`. */
  series: Map<string, string>;
  /** The same names without the unit, for axis titles that state it once. */
  axis: Map<string, string>;
}

/** Acquisitions of one metric get an `acquisitionNameSuffixes` suffix to keep names distinct. */
export function runChartNames(data: RunDataResponse, overlay?: RunAssayOverlay): RunChartNames {
  const groups = overlay ? assaySeriesForSnapshot(overlay.results, overlay.samples).series : [];
  const entries = [
    ...data.variables.map((variable) => ({
      id: variable.series_id,
      metricCode: variable.variable_name,
      descriptor: variable.descriptor,
      name: formatMetricLabel(variable.variable_display_name, variable.unit),
      axisName: metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null),
    })),
    ...groups.map((group) => ({
      id: group.key,
      metricCode: group.metricCode,
      descriptor: group.descriptor,
      name: group.metricName,
      axisName: group.metricName,
    })),
  ];
  const suffixes = acquisitionNameSuffixes(entries);
  const named = (pick: (entry: (typeof entries)[number]) => string) =>
    new Map(entries.map((entry, index) => [entry.id, withSuffix(pick(entry), suffixes[index])]));
  return { series: named((entry) => entry.name), axis: named((entry) => entry.axisName) };
}

/**
 * Colour by variable `series_id` or assay group key: the caller's `seriesColorSlots` when it
 * gives them, so the overlay matches the chips and panels beside it, else plot position.
 */
export function runSeriesColors(
  data: RunDataResponse,
  theme: ChartTheme,
  overlay?: RunAssayOverlay,
  slots?: ReadonlyMap<string, number>
): Map<string, string> {
  const ids = [
    ...data.variables.map((variable) => variable.series_id),
    ...(overlay
      ? assaySeriesForSnapshot(overlay.results, overlay.samples).series.map((group) => group.key)
      : []),
  ];
  return new Map(ids.map((id, index) => [id, seriesColorFor(slots?.get(id) ?? index, theme)]));
}

function nameOf(names: ReadonlyMap<string, string>, id: string): string {
  return names.get(id) ?? id;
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

export function hasRunTimeSeriesPoints(data: RunDataResponse, overlay?: RunAssayOverlay): boolean {
  return (
    data.variables.some((variable) => variable.times.length > 0) ||
    Boolean(
      overlay &&
        assaySeriesForSnapshot(overlay.results, overlay.samples).series.some(
          (entry) => entry.points.length
        )
    )
  );
}

/**
 * Independent assay acquisitions explicitly assigned to the chart layout.
 * A non-good result gets the same hollow marker a flagged curve point does:
 * drawn filled it is handed over as ordinary data (`docs/contracts/run-data.md`).
 */
export function buildRunAssayScatterSeries(
  data: RunDataResponse,
  theme: ChartTheme,
  layout: PlotLayout,
  overlay: RunAssayOverlay,
  slots?: ReadonlyMap<string, number>
): RunAssayChartSeries[] {
  const groups = assaySeriesForSnapshot(overlay.results, overlay.samples).series;
  const names = runChartNames(data, overlay).series;
  const colors = runSeriesColors(data, theme, overlay, slots);
  const hidden = new Set(layout.hidden);
  const series: RunAssayChartSeries[] = [];
  groups.forEach((group) => {
    const name = nameOf(names, group.key);
    if (hidden.has(group.key) || !layout.axes.some((axis) => axis.variables.includes(group.key)))
      return;
    const good: [number, number][] = [];
    const flagged: FlaggedPoint[] = [];
    for (const point of group.points) {
      if (point.censoring) continue;
      if (point.quality === 'good') good.push([point.hours, point.value]);
      else flagged.push(point);
    }
    const color = colors.get(group.key)!;
    const axisIndex = placementOf(layout, group.key).axisIndex;
    if (good.length > 0)
      series.push({
        id: group.key,
        name,
        type: 'scatter',
        data: good,
        symbolSize: ASSAY_GOOD_MARKER_PX,
        yAxisIndex: axisIndex,
        itemStyle: { color },
        emphasis: { focus: 'series' },
      });
    series.push(
      ...[
        ...flaggedAssaySeries(name, flagged, color, group.key),
        ...censoredAssaySeries(name, group.points, color, group.key),
      ].map((entry) => ({
        ...entry,
        yAxisIndex: axisIndex,
        tooltip: { show: true },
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
  layout: PlotLayout,
  overlay?: RunAssayOverlay,
  slots?: ReadonlyMap<string, number>
): RunFlaggedScatterSeries[] {
  const hidden = new Set(layout.hidden);
  const names = runChartNames(data, overlay).series;
  const colors = runSeriesColors(data, theme, overlay, slots);
  return data.variables.flatMap((variable) => {
    if (hidden.has(variable.series_id)) return [];
    return flaggedPointSeries(
      nameOf(names, variable.series_id),
      flaggedPointsOf(variable),
      colors.get(variable.series_id)!,
      variable.series_id
    ).map((series) => ({
      ...series,
      yAxisIndex: placementOf(layout, variable.series_id).axisIndex,
    }));
  });
}

/** Mark isolated readings in curves whose regular symbols are hidden. */
export function buildRunIsolatedScatterSeries(
  data: RunDataResponse,
  series: readonly RunChartSeries[]
): ScatterSeriesOption[] {
  const variables = new Map(data.variables.map((variable) => [variable.series_id, variable]));
  return series.flatMap((entry) =>
    entry.type === 'line' && !entry.showSymbol
      ? isolatedPointSeries(
          entry.data,
          {
            id: `__fermplot_isolated__${entry.id}`,
            name: entry.name,
            symbol: entry.symbol,
            yAxisIndex: entry.yAxisIndex,
            color: entry.itemStyle.color,
          },
          flaggedPointsOf(variables.get(entry.id)!)
        )
      : []
  );
}

export function buildRunTimeSeriesSeries(
  data: RunDataResponse,
  theme: ChartTheme,
  layout: PlotLayout,
  overlay?: RunAssayOverlay,
  slots?: ReadonlyMap<string, number>
): RunChartSeries[] {
  const hidden = new Set(layout.hidden);
  const names = runChartNames(data, overlay).series;
  const colors = runSeriesColors(data, theme, overlay, slots);
  const lineSeries: RunChartSeries[] = [];

  data.variables.forEach((variable) => {
    if (hidden.has(variable.series_id)) return;
    const color = colors.get(variable.series_id)!;
    const { axisIndex, seriesIndex } = placementOf(layout, variable.series_id);
    const nonNullCount = variable.values.reduce<number>(
      (count, value) => (value == null ? count : count + 1),
      0
    );
    const presentation = gapAwareSeries(
      variable.times.map((time, idx) => [time, variable.values[idx]]),
      variable.gap_after
    );

    if (variable.descriptor.acquisition.source_kind === 'assay') {
      lineSeries.push({
        id: variable.series_id,
        name: nameOf(names, variable.series_id),
        type: 'scatter',
        data: variable.times.flatMap((hours, index) => {
          const value = variable.values[index];
          return value === null || variable.qualities[index] !== 'good'
            ? []
            : [[hours, value] as [number, number]];
        }),
        symbolSize: 10,
        yAxisIndex: axisIndex,
        itemStyle: { color },
        emphasis: { focus: 'series' },
      });
      return;
    }
    lineSeries.push({
      ...baseSeries(),
      id: variable.series_id,
      name: nameOf(names, variable.series_id),
      type: 'line' as const,
      data: presentation.points,
      placeholderIndices: presentation.placeholderIndices,
      showSymbol: showMarkers(nonNullCount),
      symbol: markerSymbolFor(axisIndex, seriesIndex),
      yAxisIndex: axisIndex,
      itemStyle: { color },
      emphasis: { focus: 'series' as const },
      ...(presentation.gapSpans.length > 0
        ? {
            markArea: {
              silent: true as const,
              label: { show: false as const },
              data: presentation.gapSpans.map((gap) => [
                {
                  name: 'Data gap',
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
  return [...lineSeries, ...buildRunAssayScatterSeries(data, theme, layout, overlay, slots)];
}

/** What a log axis on the overlay leaves out, and what it still draws. */
export interface RunAxisLogSummary {
  axisId: AxisId;
  omitted: number;
  drawn: number;
}

/**
 * Per-axis counts for the log axes of a layout, so the overlay can state the exclusion.
 * Each stored reading is counted once, whatever number of series draws it.
 */
export function runTimeSeriesLogOmissions(
  data: RunDataResponse,
  layout: PlotLayout,
  axisScales: ReadonlyMap<AxisId, YAxisScale>,
  overlay?: RunAssayOverlay
): RunAxisLogSummary[] {
  const visible: PlotLayout = { axes: drawnAxes(layout), hidden: layout.hidden };
  const hidden = new Set(layout.hidden);
  const counts = visible.axes.map((axis) => ({ axisId: axis.id, omitted: 0, drawn: 0 }));
  const tally = (axisIndex: number, value: number | null | undefined) => {
    const entry = counts[axisIndex];
    if (!entry || value == null) return;
    if (isLogDrawable(value)) entry.drawn += 1;
    else entry.omitted += 1;
  };

  for (const variable of data.variables) {
    if (hidden.has(variable.series_id)) continue;
    const { axisIndex } = placementOf(visible, variable.series_id);
    for (const value of variable.values) tally(axisIndex, value);
  }
  if (overlay) {
    for (const group of assaySeriesForSnapshot(overlay.results, overlay.samples).series) {
      if (hidden.has(group.key) || !visible.axes.some((axis) => axis.variables.includes(group.key)))
        continue;
      const { axisIndex } = placementOf(visible, group.key);
      for (const point of group.points) tally(axisIndex, point.value);
    }
  }
  return counts.filter((entry) => axisScales.get(entry.axisId) === 'log');
}
