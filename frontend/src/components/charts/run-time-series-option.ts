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
import {
  axisLayout,
  axisTitle,
  drawnAxes,
  SERIES_COLORS,
  SERIES_COLORS_DARK,
} from './run-time-series-layout';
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
 * ~335px, where the spacing is still ~51px. That is a narrow-viewport problem the
 * plot builder answers by drawing fewer axes, not one to shrink this for.
 */
const Y_AXIS_NAME_GAP = 45;

/**
 * Room, in px, below the plot for the x-axis tick labels and the axis name.
 *
 * With `containLabel` the name is drawn *inside* this band, its lowest pixel
 * `band - 16` above the canvas bottom -- measured through the SVG renderer at
 * every canvas size -- so 26 leaves the name 10px of margin whatever the height.
 */
export const X_AXIS_BAND_PX = 26;

/**
 * Extra room, in px, a *drawn* zoom slider needs below that.
 *
 * ECharts pins a horizontal slider a fixed distance above the canvas bottom --
 * 30px of filler, a 7px edge gap and the 7px move handle it draws while
 * `brushSelect` is on, which is its default
 * (`echarts/lib/component/dataZoom/SliderZoomView.js:60-63,135-151`) -- so it is
 * an absolute band, not a share of the height. This band shipped as `'15%'`,
 * which is why it worked at 450px tall (67.5px, 7.5px of clearance) and drew the
 * axis name 15px *inside* the slider at the 300px a phone gets.
 */
const ZOOM_SLIDER_BAND_PX = 44;

/** The band for a chart that draws the slider, which is every on-screen one. */
export const BOTTOM_BAND_PX = X_AXIS_BAND_PX + ZOOM_SLIDER_BAND_PX;

/**
 * Canvas width, in px, up to which the legend labels are elided.
 *
 * Same threshold the comparison chart splits on
 * (`features/comparison/lib/comparison-chart-options.ts:286-325`), so the two
 * charts stop naming their series in full at the same width -- though only this
 * one restores whole names above it, where the comparison chart keeps eliding at
 * a wider 260px.
 *
 * A phone's chart is narrower than its 390px viewport once the page and card
 * padding are taken off, and at that width the legend fits about two items.
 * Eliding is what leaves room for the scroll arrows that reach the rest; the
 * narrow branch shrinks those arrows and the colour swatches too.
 *
 * Not the same number as `useIsMobile`'s 768: this one is about the canvas the
 * legend is drawn on, so 600-767px gets the short canvas with whole labels.
 */
const NARROW_LEGEND_MAX_WIDTH_PX = 600;

/** Width, in px, of the label text box the narrow branch truncates within. */
const NARROW_LEGEND_LABEL_WIDTH_PX = 120;

export interface RunTimeSeriesOptionInput {
  isDark: boolean;
  /** Measured container width in px, or null before the ResizeObserver reports. */
  width: number | null;
  overlay?: RunAssayOverlay;
  /**
   * Whether this figure gets the zoom slider. Off for the publication export,
   * which is a figure rather than a control: it costs the slider its `dataZoom`
   * entry *and* the band reserved to clear it, so the two cannot disagree and
   * leave a 44px gap under an export with nothing in it.
   */
  drawsZoomSlider?: boolean;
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
  { isDark, width, overlay, drawsZoomSlider = true }: RunTimeSeriesOptionInput
): RunTimeSeriesOption {
  const colors = isDark ? SERIES_COLORS_DARK : SERIES_COLORS;
  const axisColor = isDark ? '#e5e7eb' : '#333';
  const gridColor = isDark ? '#27272a' : '#e5e7eb';

  // Resolve `hidden` once, here. The invariant to keep is that the list `yAxis`
  // is mapped from and the list `placementOf` searches are the same one --
  // filtering only the former is what would slide every series onto the wrong
  // axis.
  const visible: PlotLayout = { axes: drawnAxes(layout), hidden: layout.hidden };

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
      bottom: drawsZoomSlider ? BOTTOM_BAND_PX : X_AXIS_BAND_PX,
      top: 50,
      containLabel: true,
    },
    dataZoom: [
      { type: 'inside', start: 0, end: 100 },
      ...(drawsZoomSlider ? [{ type: 'slider' as const, start: 0, end: 100 }] : []),
    ],
    // The second unit has no query, which makes it the media *default*: ECharts
    // merges a matching unit's option into the current one and never unmerges it
    // (`echarts/lib/model/Global.js:205-212`), and a default unit is the
    // mechanism it offers for getting back -- it is applied whenever no query
    // matches (`echarts/lib/model/OptionManager.js:174-186`, whose own FIXME
    // notes that without one "the change by media query can not be recorvered").
    // So the default has to restate every key the narrow unit sets, or that key
    // outlives the width that earned it. A test pins the two key sets.
    media: [
      {
        query: { maxWidth: NARROW_LEGEND_MAX_WIDTH_PX },
        option: {
          legend: {
            itemWidth: 18,
            pageIconSize: 10,
            textStyle: {
              color: axisColor,
              width: NARROW_LEGEND_LABEL_WIDTH_PX,
              overflow: 'truncate',
              ellipsis: '…',
            },
            // The tooltip is what makes an elided name readable again, so it is
            // only earned where the labels are elided.
            tooltip: { show: true, confine: true },
          },
        },
      },
      {
        option: {
          legend: {
            // Neutral values, restated: this unit's job is to undo the narrow
            // one. The two sizes are ECharts' own defaults; `width: undefined` is
            // the honest reversal of a width, and zrender's merge assigns own
            // keys whatever their value.
            itemWidth: 25,
            pageIconSize: 15,
            textStyle: {
              color: axisColor,
              width: undefined,
              overflow: 'none',
              // Not ECharts' default ('...'), and inert anyway while nothing is
              // elided -- restated only so the key sets match.
              ellipsis: '…',
            },
            tooltip: { show: false, confine: false },
          },
        },
      },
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
