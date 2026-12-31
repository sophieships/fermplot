import type { EChartsOption, LineSeriesOption, ScatterSeriesOption } from 'echarts';
import { isolatedPointSeries } from '@/components/charts/isolated-point-markers';
import type { EffectsFit, EffectsScreeningFit } from '@/lib/api/endpoints/study-results';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { countLabel } from '@/lib/count-label';
import { escapeHtml } from '@/lib/escape-html';
import {
  comparisonFormatter,
  formatMeasurement,
  formatMeasurementValue,
  formatTickValue,
  type MeasurementFormatter,
  orderComparisons,
} from '@/lib/format-measurement';
import { blockLabel } from '@/lib/results-display';
import { formatUnitSymbol } from '@/lib/units';
import { factorLevels, settingFactors } from './effects-display';
import { coincidentPointOffset, plotExtent, REFERENCE_LINE } from './factor-plot';
import { intervalFormatter, screeningComparisons, screeningNotes } from './printed-comparisons';

const PREDICTED = 'Predicted, not run';
const CENTER = 'Center point';
const HEATMAP_LABEL_STEP = 6;

interface FactorAxis {
  label: string;
  levels: string[];
  numeric: boolean;
  unit: string | null;
}

interface PlotLegend {
  label: string;
  color: string;
  symbol: 'line' | 'center' | 'hollow';
  dash?: number[];
}

export interface EffectsPlot {
  title: string;
  description: string;
  option: EChartsOption;
  legend: PlotLegend[];
  /** The plotted numbers, where no other table prints them. Each row starts with its setting. */
  table?: { label: string; headings: string[]; rows: string[][] };
}

type Mean = EffectsFit['cells'][number] | EffectsFit['margins'][number];
type MeanAtLevel = Mean & { x: string };

interface MeanSeries {
  name: string;
  points: MeanAtLevel[];
}

function factorAxis(fit: EffectsFit, factor: string): FactorAxis {
  const numeric = Object.hasOwn(fit.numeric_factor_units, factor);
  const unit = numeric ? formatUnitSymbol(fit.numeric_factor_units[factor]) : null;
  return {
    label: unit ? `${factor} (${unit})` : factor,
    levels: factorLevels(fit, factor),
    numeric,
    unit,
  };
}

function axisCoordinate(axis: FactorAxis, level: string) {
  return axis.numeric ? Number(level) : level;
}

function plotOption(
  axis: FactorAxis,
  vertical: string,
  values: number[],
  series: (ScatterSeriesOption | LineSeriesOption)[],
  theme: ChartTheme,
  minimum?: { x: number; y: number }
): EChartsOption {
  const axisStroke = { lineStyle: { color: theme.axis } };
  const axisName = {
    nameLocation: 'middle' as const,
    nameTextStyle: { color: theme.foreground, fontFamily: theme.sans },
    axisLine: axisStroke,
  };
  const valueLabel = { color: theme.axis, formatter: (value: number) => formatTickValue(value) };
  return {
    animation: CHART_ANIMATION,
    grid: { left: 80, right: 28, top: 12, bottom: 52 },
    tooltip: {
      trigger: 'item',
      confine: true,
      backgroundColor: theme.card,
      borderColor: theme.border,
      textStyle: { color: theme.foreground },
      extraCssText: 'max-width: 360px; white-space: normal; overflow-wrap: anywhere;',
    },
    xAxis: {
      ...(axis.numeric
        ? {
            ...baseValueAxis(),
            ...plotExtent(axis.levels.map(Number)),
            ...(minimum && { min: minimum.x }),
            axisLabel: valueLabel,
            splitLine: { show: false },
          }
        : {
            type: 'category' as const,
            data: axis.levels,
            axisLabel: { color: theme.axis, width: 80, overflow: 'truncate' },
            axisTick: { ...axisStroke, alignWithLabel: true },
          }),
      ...axisName,
      name: axis.label,
      nameGap: 32,
    },
    yAxis: {
      ...baseValueAxis(),
      ...plotExtent(values),
      ...(minimum && { min: minimum.y }),
      ...axisName,
      name: vertical,
      nameGap: 58,
      axisLabel: valueLabel,
      splitLine: { lineStyle: { color: theme.grid } },
    },
    series,
  };
}

function tooltip(lines: string[]) {
  return lines.map(escapeHtml).join('<br/>');
}

/** One precision for a grid axis, enough to tell every different setting apart. */
function gridFormatter(values: readonly number[]) {
  return comparisonFormatter(orderComparisons(values));
}

/** One precision for a whole surface, enough to tell its lowest value from its highest. */
function spreadFormatter(values: readonly number[]) {
  return comparisonFormatter([
    { values, compare: (...printed) => Math.sign(Math.max(...printed) - Math.min(...printed)) },
  ]);
}

export function fittedResponsePlot(
  fit: EffectsFit,
  label: string,
  unit: string | undefined,
  theme: ChartTheme
): EffectsPlot[] {
  const grid = fit.fitted_grid;
  if (!grid) return [];
  const [x, y] = grid.axes;
  const [first, second] = grid.factors;
  const axis = factorAxis(fit, first);
  const vertical = labelWithUnit(label, unit);
  const estimates = grid.estimates.filter((value) => value !== null);
  if (!x?.length || !estimates.length) return [];
  const estimateText = spreadFormatter(estimates);
  if (!y?.length) {
    const data = x.map<[number, number | null]>((point, index) => [point, grid.estimates[index]]);
    const format = gridFormatter(x);
    const series: LineSeriesOption = {
      type: 'line',
      data,
      showSymbol: false,
      lineStyle: { color: theme.series[0], width: 2 },
      tooltip: {
        formatter: (params) => {
          const { dataIndex } = Array.isArray(params) ? params[0] : params;
          return tooltip([
            `${axis.label}: ${format(x[dataIndex])}`,
            `${label}: ${estimateText(grid.estimates[dataIndex], unit)}`,
          ]);
        },
      },
    };
    return [
      {
        title: 'Fitted dose curve',
        description: `Fitted ${label} by ${first}.`,
        option: plotOption(
          axis,
          vertical,
          estimates,
          [series, ...isolatedPointSeries(data, { color: theme.series[0] }, [])],
          theme
        ),
        legend: [],
        table: {
          label: vertical,
          headings: [axis.label, 'Fitted value'],
          rows: x.map((point, index) => [format(point), estimateText(grid.estimates[index])]),
        },
      },
    ];
  }

  const secondAxis = factorAxis(fit, second);
  const columnText = gridFormatter(x);
  const rowText = gridFormatter(y);
  const data = grid.estimates.flatMap((estimate, index) =>
    estimate === null ? [] : [[index % x.length, Math.floor(index / x.length), estimate]]
  );
  const heatmapAxis = (name: string, values: number[], format: MeasurementFormatter) => ({
    type: 'category' as const,
    name,
    nameLocation: 'middle' as const,
    data: values.map(String),
    axisLabel: {
      color: theme.axis,
      interval: HEATMAP_LABEL_STEP - 1,
      formatter: (value: string) => format(Number(value)),
    },
    nameTextStyle: { color: theme.foreground },
    axisTick: { show: false },
  });
  const minimum = Math.min(...estimates);
  return [
    {
      title: 'Fitted response surface',
      description: `Heatmap of fitted ${label} by ${first} and ${second}.`,
      legend: [],
      option: {
        animation: CHART_ANIMATION,
        grid: { left: 80, right: 82, top: 16, bottom: 52 },
        xAxis: { ...heatmapAxis(axis.label, x, columnText), nameGap: 30 },
        yAxis: { ...heatmapAxis(secondAxis.label, y, rowText), nameGap: 58 },
        visualMap: {
          min: minimum,
          max: Math.max(...estimates),
          right: 0,
          top: 'middle',
          textStyle: { color: theme.foreground },
          formatter: (value) => estimateText(Number(value), unit),
          inRange: { color: ['#253494', '#2c7fb8', '#7fcdbb', '#ffffcc'] },
        },
        tooltip: {
          trigger: 'item',
          confine: true,
          formatter: (params) => {
            const { dataIndex } = Array.isArray(params) ? params[0] : params;
            const [column, row, estimate] = data[dataIndex];
            return tooltip([
              `${axis.label}: ${columnText(x[column])}`,
              `${secondAxis.label}: ${rowText(y[row])}`,
              `${label}: ${estimateText(estimate, unit)}`,
            ]);
          },
        },
        series: [{ type: 'heatmap', data }],
      },
      table: {
        label: vertical,
        headings: [`${secondAxis.label} \\ ${axis.label}`, ...x.map((value) => columnText(value))],
        rows: y.map((value, row) => [
          rowText(value),
          ...x.map((_, column) => estimateText(grid.estimates[row * x.length + column])),
        ]),
      },
    },
  ];
}

export function halfNormalPlot(
  fit: EffectsScreeningFit,
  unit: string | undefined,
  theme: ChartTheme
): EffectsPlot {
  const axis = {
    label: 'Half-normal quantile',
    numeric: true,
    levels: fit.effects.map(({ plotting_position }) => String(plotting_position)),
    unit: null,
  };
  const vertical =
    fit.scale === 'log' ? 'Effect magnitude (ratio)' : labelWithUnit('|Effect|', unit);
  const margins = [
    { label: 'Margin of error', value: fit.me, color: theme.series[1] },
    { label: 'Simultaneous margin of error', value: fit.sme, color: theme.series[2] },
  ];
  const format = comparisonFormatter(screeningComparisons(fit));
  const series: ScatterSeriesOption = {
    type: 'scatter',
    symbolSize: 9,
    itemStyle: { color: theme.series[0], opacity: 1 },
    data: fit.effects.map((effect) => ({
      name: effect.term,
      value: [effect.plotting_position, effect.abs_effect],
      symbol: effect.beyond_me ? 'diamond' : 'circle',
    })),
    markLine: {
      ...REFERENCE_LINE,
      data: margins.map(({ label, value, color }) => ({
        name: label,
        yAxis: value,
        lineStyle: { color, width: 2, type: 'dashed' },
      })),
    },
    tooltip: {
      formatter: (params) => {
        const effect = fit.effects[Array.isArray(params) ? params[0].dataIndex : params.dataIndex];
        const notes = screeningNotes(format, effect, fit);
        return tooltip([
          effect.term,
          `${vertical}: ${format(effect.abs_effect)}`,
          ...(notes.me ? [`Beyond margin of error: ${notes.me}`] : []),
          ...(notes.sme ? [`Beyond simultaneous margin of error: ${notes.sme}`] : []),
        ]);
      },
    },
  };
  return {
    title: 'Half-normal plot',
    description: `${vertical} by half-normal quantile, with margin of error and simultaneous margin of error.`,
    legend: margins.map(({ label, value, color }) => ({
      label: `${label} ${fit.scale === 'log' ? `×${format(value)}` : format(value, unit)}`,
      color,
      symbol: 'line',
      dash: [5, 3],
    })),
    option: plotOption(
      axis,
      vertical,
      [...fit.effects.map((effect) => effect.abs_effect), fit.me, fit.sme],
      [series],
      theme,
      { x: 0, y: fit.scale === 'log' ? 1 : 0 }
    ),
  };
}

export function rawResponsePlot(
  fit: EffectsFit,
  factor: string,
  label: string,
  unit: string | undefined,
  theme: ChartTheme
): EffectsPlot {
  const axis = factorAxis(fit, factor);
  const factorIndex = settingFactors(fit).indexOf(factor);
  const byId = new Map(fit.design_points.map((point) => [point.unit_id, point]));
  const counts = new Map<string, number>();
  const points = fit.units
    .map((unit) => {
      const point = byId.get(unit.unit_id)!;
      const level = point.levels[factorIndex];
      const index = counts.get(level) ?? 0;
      counts.set(level, index + 1);
      return { unit, level, index, center: point.center, block: point.block };
    })
    .sort((a, b) => Number(a.center) - Number(b.center));
  const vertical = fit.scale === 'log' ? `${label} (natural log)` : labelWithUnit(label, unit);
  const series: ScatterSeriesOption = {
    type: 'scatter',
    data: points.map((point) => ({
      name: [point.unit.unit_name, point.center ? CENTER : null].filter(Boolean).join(' · '),
      value: [axisCoordinate(axis, point.level), point.unit.response],
      symbolOffset: [coincidentPointOffset(point.index, counts.get(point.level)!), 0],
      symbol: point.center ? 'diamond' : 'circle',
      symbolSize: point.center ? 11 : 8,
      itemStyle: {
        color: theme.series[point.center ? 1 : 0],
        borderColor: theme.card,
        borderWidth: 1,
        opacity: 1,
      },
    })),
    tooltip: {
      formatter: (params) => {
        const point = points[Array.isArray(params) ? params[0].dataIndex : params.dataIndex];
        const response = formatMeasurement(point.unit.response, fit.scale === 'raw' ? unit : null);
        return tooltip([
          point.unit.unit_name,
          `${axis.label}: ${point.level}`,
          `${fit.scale === 'log' ? vertical : label}: ${response}`,
          blockLabel(point.block),
          ...(point.center ? [CENTER] : []),
        ]);
      },
    },
  };
  const centers = points.filter((point) => point.center).length;
  return {
    title: `Raw responses by ${factor}`,
    description: `${vertical} by ${axis.label}. ${countLabel(points.length, 'fitted unit')}, ${countLabel(centers, 'center point')}.`,
    option: plotOption(
      axis,
      vertical,
      points.map((point) => point.unit.response),
      [series],
      theme
    ),
    legend: centers ? [{ label: CENTER, color: theme.series[1], symbol: 'center' }] : [],
  };
}

function labelWithUnit(label: string, unit: string | undefined) {
  const symbol = formatUnitSymbol(unit);
  return symbol ? `${label} (${symbol})` : label;
}

function predicted(point: Mean) {
  return 'run' in point && !point.run;
}

function meanSeries(
  group: MeanSeries,
  axis: FactorAxis,
  unit: string | undefined,
  intervalLabel: string,
  color: string,
  theme: ChartTheme
): LineSeriesOption {
  return {
    ...baseSeries(),
    type: 'line',
    name: group.name,
    symbolSize: 8,
    showAllSymbol: true,
    z: 6,
    lineStyle: { color, width: 2 },
    data: group.points.map((point) => ({
      name: predicted(point) ? PREDICTED : undefined,
      value: [axisCoordinate(axis, point.x), point.estimate],
      symbol: 'circle',
      itemStyle: {
        color: predicted(point) ? theme.card : color,
        borderColor: color,
        borderWidth: 2,
      },
    })),
    markLine: {
      silent: true,
      symbol: 'rect',
      symbolSize: [8, 2],
      symbolRotate: 0,
      label: { show: false },
      lineStyle: { color, type: 'solid', opacity: 0.7 },
      data: group.points.flatMap((point) => {
        if (point.low == null || point.high == null) return [];
        const x = axisCoordinate(axis, point.x);
        return [
          [
            { name: predicted(point) ? PREDICTED : group.name, coord: [x, point.low] },
            { coord: [x, point.high] },
          ],
        ];
      }),
    },
    tooltip: {
      formatter: (params) => {
        const point = group.points[Array.isArray(params) ? params[0].dataIndex : params.dataIndex];
        const format = intervalFormatter(point);
        return tooltip([
          group.name,
          `${axis.label}: ${point.x}`,
          `Mean: ${format(point.estimate, unit)}`,
          ...(point.low == null || point.high == null
            ? []
            : [`${intervalLabel}: ${format(point.low, unit)} to ${format(point.high, unit)}`]),
          ...('run' in point
            ? [predicted(point) ? PREDICTED : countLabel(point.units, 'fitted unit')]
            : []),
        ]);
      },
    },
  };
}

function meanPlot(
  title: string,
  fit: EffectsFit,
  axis: FactorAxis,
  groups: MeanSeries[],
  unit: string | undefined,
  theme: ChartTheme,
  interaction: boolean
): EffectsPlot {
  const interval = `${formatMeasurementValue(100 * (1 - fit.test_level))}% interval`;
  const vertical = labelWithUnit(fit.scale === 'log' ? 'Geometric mean' : 'Mean', unit);
  const colorAt = (index: number) => theme.series[index % theme.series.length];
  const points = groups.flatMap(({ points }) => points);
  const values = points.flatMap(({ estimate, low, high }) =>
    low == null || high == null ? [estimate] : [estimate, low, high]
  );
  const legend: PlotLegend[] = interaction
    ? groups.map(({ name }, index) => ({ label: name, color: colorAt(index), symbol: 'line' }))
    : [];
  if (points.some(predicted))
    legend.push({ label: PREDICTED, color: theme.foreground, symbol: 'hollow' });
  const series = groups.map((group, index) =>
    meanSeries(group, axis, unit, interval, colorAt(index), theme)
  );
  return {
    title,
    description: `${vertical} by ${axis.label}. ${countLabel(points.length, 'mean')} with ${interval}s where available.`,
    option: plotOption(axis, vertical, values, series, theme),
    legend,
  };
}

export function mainEffectPlot(
  fit: EffectsFit,
  factor: string,
  unit: string | undefined,
  theme: ChartTheme
): EffectsPlot {
  const axis = factorAxis(fit, factor);
  const points = fit.margins.flatMap((margin) =>
    margin.factor === factor && margin.level !== null ? [{ ...margin, x: margin.level }] : []
  );
  return meanPlot(
    `Main effect of ${factor}`,
    fit,
    axis,
    [{ name: factor, points }],
    unit,
    theme,
    false
  );
}

export function interactionPlots(fit: EffectsFit, unit: string | undefined, theme: ChartTheme) {
  const pairs = [...fit.interaction_means];
  const categorical = fit.factors.filter(
    (factor) => fit.factor_coding[factor].kind === 'categorical'
  );
  if (categorical.length === 2)
    pairs.unshift({ factors: [categorical[0], categorical[1]], cells: fit.cells });
  return pairs.map(({ factors: [x, line], cells }) => {
    const axis = factorAxis(fit, x);
    const lineAxis = factorAxis(fit, line);
    const byLevel = new Map<string, MeanAtLevel[]>(lineAxis.levels.map((level) => [level, []]));
    for (const cell of cells) byLevel.get(cell.levels[1])!.push({ ...cell, x: cell.levels[0] });
    const groups = [...byLevel].map(([level, points]) => ({
      name: `${line} ${level}${lineAxis.unit ? ` ${lineAxis.unit}` : ''}`,
      points,
    }));
    return meanPlot(`${x} × ${line} interaction`, fit, axis, groups, unit, theme, true);
  });
}
