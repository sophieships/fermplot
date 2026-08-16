import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  LegendComponentOption,
  ToolboxComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import type { AxisId, PlotLayout } from '@/lib/validation/plot-layout.schema';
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
 * labels, so it tracks the widest label a value axis is likely to draw, and
 * `AXIS_NAME_ROOM_PX` is sized to hold it plus the glyphs. The render test in
 * `run-time-series-option.test.tsx` catches a gap big enough to push a name off
 * a 1200px canvas, which leaves it some slack -- it is a backstop, not a proof
 * that the two constants agree.
 *
 * Being a constant, it also stops clearing its neighbour once the axes are
 * closer together than the gap plus the rotated name's half glyph height:
 * measured, a four-axis run crowds below ~440px and a three-axis one below
 * ~335px, where the spacing is still ~51px. That is a narrow-viewport problem for the
 * picker in #465 to answer by showing fewer axes, not by shrinking this.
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
  // nothing. The invariant to keep is that the list `yAxis` is mapped from and
  // the list `placementOf` searches are the same one -- filtering only the
  // former is what would slide every series onto the wrong axis.
  const hiddenVariables = new Set(layout.hidden);
  const drawn = layout.axes
    .map((axis) => ({
      ...axis,
      variables: axis.variables.filter((name) => !hiddenVariables.has(name)),
    }))
    .filter((axis) => axis.variables.length > 0);
  // Hiding every variable would leave `yAxis: []`, which ECharts throws on.
  // An empty plot that still has its scales beats a crash, and only #465's
  // picker can get here anyway.
  const visible: PlotLayout = {
    axes: drawn.length > 0 ? drawn : layout.axes,
    hidden: layout.hidden,
  };

  // Placement follows the order the axes are *drawn* in, not the ids they were
  // stored under: id 1 is the left-hand axis, so a layout that has lost its
  // first axis to `hidden` would otherwise put every survivor on the right and
  // still reserve a left margin for a name nothing draws.
  const placedIds = visible.axes.map((_, index) => (index + 1) as AxisId);
  const placement = axisLayout(width, placedIds);
  const displayNames = new Map(
    data.variables.map((variable) => [variable.variable_name, variable.variable_display_name])
  );
  const colorByVariable = new Map(
    data.variables.map((variable, index) => [variable.variable_name, colors[index % colors.length]])
  );

  // With one axis there is nothing to tell apart, so it keeps the neutral axis
  // line it shipped with. It does gain a name -- that much is the point of the
  // change -- and markers when it is short enough.
  const multiAxis = visible.axes.length > 1;

  const yAxis = visible.axes.map((axis, index) => ({
    type: 'value' as const,
    name: axisTitle(axis, displayNames),
    nameLocation: 'middle' as const,
    nameGap: Y_AXIS_NAME_GAP,
    position: placement.positions[placedIds[index]].position,
    offset: placement.positions[placedIds[index]].offset,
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
    // No saveAsImage: it wrote a canvas PNG at the on-screen size and theme,
    // which is the export the data tab's Export menu replaces (#466). Two
    // buttons producing different figures is worse than one.
    toolbox: {
      feature: {
        dataZoom: { yAxisIndex: 'none' },
        restore: {},
      },
      iconStyle: { borderColor: axisColor },
    },
    // Every axis count uses the engine's margins, single included: the name
    // reserve is what keeps a name on the canvas, and a lone left-hand axis has
    // one too. The old '3%' left it clipped below ~800px and fully off-canvas
    // below ~560px once the axis gained a name.
    grid: {
      left: placement.gridLeft,
      right: placement.gridRight,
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
