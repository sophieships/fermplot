import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  LegendComponentOption,
  ToolboxComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import { axisLayout, axisTitle } from './run-time-series-layout';
import { buildRunTimeSeriesSeries, type RunAssayOverlay } from './run-time-series-options';

/** Narrows series to the charts `run-time-series-chart.tsx` registers. */
export type RunTimeSeriesOption = ComposeOption<
  | DataZoomComponentOption
  | GridComponentOption
  | LegendComponentOption
  | LineSeriesOption
  | ScatterSeriesOption
  | ToolboxComponentOption
  | TooltipComponentOption
>;

const SERIES_COLORS = [
  '#2563eb',
  '#22c55e',
  '#f59e42',
  '#a855f7',
  '#ec4899',
  '#14b8a6',
  '#f43f5e',
  '#8b5cf6',
  '#06b6d4',
  '#84cc16',
];

const SERIES_COLORS_DARK = [
  '#60a5fa',
  '#34d399',
  '#fbbf24',
  '#c084fc',
  '#f472b6',
  '#2dd4bf',
  '#fb7185',
  '#a78bfa',
  '#22d3ee',
  '#a3e635',
];

/**
 * Distance from the axis line to its name, in px. It has to clear the tick
 * labels, so it tracks the widest label a value axis is likely to draw; the
 * name reserve in the layout engine is sized to hold this plus the glyphs, and
 * the render test in `run-time-series-option.test.tsx` fails if it stops doing
 * so.
 */
const Y_AXIS_NAME_GAP = 45;

export interface RunTimeSeriesOptionInput {
  isDark: boolean;
  /** Measured container width in px, or null before the ResizeObserver reports. */
  width: number | null;
  overlay?: RunAssayOverlay;
}

/**
 * Build the ECharts option for a run's time series.
 *
 * Pure so the option can be asserted without mounting the chart; the component
 * supplies only what it alone knows -- the theme, the measured width, and the
 * assay overlay.
 */
export function buildRunTimeSeriesOption(
  data: RunDataResponse,
  layout: PlotLayout,
  { isDark, width, overlay }: RunTimeSeriesOptionInput
): RunTimeSeriesOption {
  const colors = isDark ? SERIES_COLORS_DARK : SERIES_COLORS;
  const axisColor = isDark ? '#e5e7eb' : '#333';
  const gridColor = isDark ? '#27272a' : '#e5e7eb';

  // Resolve `hidden` once, here. An axis whose variables are all hidden would
  // otherwise still be titled, coloured and paid for in gutter while drawing
  // nothing, and the series builder's own filtering would leave the two views
  // of the layout disagreeing about which axis a series sits on.
  const hiddenVariables = new Set(layout.hidden);
  const visible: PlotLayout = {
    axes: layout.axes
      .map((axis) => ({
        ...axis,
        variables: axis.variables.filter((name) => !hiddenVariables.has(name)),
      }))
      .filter((axis) => axis.variables.length > 0),
    hidden: layout.hidden,
  };

  const placement = axisLayout(
    width,
    visible.axes.map((axis) => axis.id)
  );
  const displayNames = new Map(
    data.variables.map((variable) => [variable.variable_name, variable.variable_display_name])
  );
  const colorByVariable = new Map(
    data.variables.map((variable, index) => [variable.variable_name, colors[index % colors.length]])
  );

  // A single axis is the pre-existing chart: no gutter to carve out and no axis
  // to tell apart from another, so it keeps the margins and the neutral axis
  // line it shipped with. It does gain a name -- that much is the point of the
  // change -- and markers when it is short enough.
  const multiAxis = visible.axes.length > 1;

  const yAxis = visible.axes.map((axis, index) => ({
    type: 'value' as const,
    name: axisTitle(axis, displayNames),
    nameLocation: 'middle' as const,
    nameGap: Y_AXIS_NAME_GAP,
    position: placement.positions[axis.id].position,
    offset: placement.positions[axis.id].offset,
    // The axis line takes the colour of the first series actually drawn on it;
    // together with the name it is what links a right-hand axis to its curves.
    axisLine: {
      lineStyle: {
        color: multiAxis ? (colorByVariable.get(axis.variables[0]) ?? axisColor) : axisColor,
      },
    },
    // Four sets of gridlines would read as noise, so only the first axis rules
    // the plot.
    splitLine: { show: index === 0, lineStyle: { color: gridColor } },
    axisLabel: { color: axisColor },
    nameTextStyle: { color: axisColor },
  }));

  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      textStyle: { color: axisColor },
      backgroundColor: isDark ? '#23272e' : '#fff',
      borderColor: isDark ? '#52525b' : '#d1d5db',
      borderWidth: 1,
    },
    legend: {
      type: 'scroll',
      top: 0,
      textStyle: { color: axisColor },
    },
    toolbox: {
      feature: {
        dataZoom: { yAxisIndex: 'none' },
        restore: {},
        saveAsImage: {},
      },
      iconStyle: { borderColor: axisColor },
    },
    grid: {
      left: multiAxis ? placement.gridLeft : '3%',
      right: multiAxis ? placement.gridRight : '4%',
      bottom: '15%',
      top: 50,
      containLabel: true,
    },
    dataZoom: [
      { type: 'inside', start: 0, end: 100 },
      { type: 'slider', start: 0, end: 100 },
    ],
    xAxis: {
      type: 'value',
      name: 'Time (h)',
      nameLocation: 'middle',
      nameGap: 30,
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      axisLabel: { color: axisColor },
      nameTextStyle: { color: axisColor },
    },
    yAxis,
    series: buildRunTimeSeriesSeries(data, colors, visible, overlay),
  };
}
