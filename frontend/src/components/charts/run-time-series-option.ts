import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  LegendComponentOption,
  MarkLineComponentOption,
  ToolboxComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import { baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { formatElapsedHours, formatMeasurement } from '@/lib/format-measurement';
import { formatMetricLabel } from '@/lib/units';
import type { AxisId, PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';
import { runEventAnnotationSeries, runEventMarkers } from './run-event-markers';
import { axisLayout, axisTitle, drawnAxes, seriesColorFor } from './run-time-series-layout';
import { buildRunTimeSeriesSeries, type RunAssayOverlay } from './run-time-series-options';

/** Narrows series to the charts `run-time-series-chart.tsx` registers. */
export type RunTimeSeriesOption = ComposeOption<
  | DataZoomComponentOption
  | GridComponentOption
  | LegendComponentOption
  | LineSeriesOption
  | MarkLineComponentOption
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

/**
 * The fields this tooltip reads; ECharts hands over a superset of them. `value`
 * is the `[time, value]` pair the series was given, and `axisValue` the x the
 * crosshair is on.
 */
export interface RunTooltipEntry {
  axisValue?: unknown;
  marker?: unknown;
  seriesName?: string;
  value?: unknown;
}

const HTML_ESCAPES: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

/**
 * ECharts renders a formatter's return value as HTML, and a series is named
 * after a metric's display name -- workspace data, so not to be trusted with
 * markup.
 */
function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (character) => HTML_ESCAPES[character]);
}

/** The number out of an entry: a line or scatter point arrives as `[x, y]`. */
function entryValue(entry: RunTooltipEntry): number | null {
  const raw = Array.isArray(entry.value) ? entry.value[1] : entry.value;
  return typeof raw === 'number' ? raw : null;
}

/**
 * Axis tooltip: the elapsed time, then one row per series carrying its unit
 * (rule 3 of `lib/chart-rules.ts`).
 *
 * Without a formatter ECharts prints the raw float -- `18.420000000000002` --
 * and no unit at all, which is the one place a reader looks for an exact value.
 */
export function formatRunTooltip(
  params: RunTooltipEntry | RunTooltipEntry[],
  unitBySeriesName: ReadonlyMap<string, string | null>
): string {
  const entries = Array.isArray(params) ? params : [params];
  const axisValue = entries[0]?.axisValue;
  const header = escapeHtml(formatElapsedHours(typeof axisValue === 'number' ? axisValue : null));
  const rows = entries.map((entry) => {
    const marker = typeof entry.marker === 'string' ? entry.marker : '';
    const name = entry.seriesName ?? '';
    // An assay overlay series is named `<metric> (assay)` and shares the
    // metric's unit; the lookup misses it, and an unknown unit prints none
    // rather than a wrong one.
    const unit = unitBySeriesName.get(name) ?? null;
    return `${marker}${escapeHtml(name)}: ${escapeHtml(formatMeasurement(entryValue(entry), unit))}`;
  });
  return [header, ...rows].join('<br/>');
}

export interface RunTimeSeriesOptionInput {
  /** The resolved design tokens; the builder never reads the DOM itself. */
  theme: ChartTheme;
  /** Measured container width in px, or null before the ResizeObserver reports. */
  width: number | null;
  overlay?: RunAssayOverlay;
  /** The run's events, drawn as markers on the time axis; absent, none are. */
  events?: readonly RunEventSummary[];
  /** The run's wall-clock start, which is what places an event on an elapsed-time axis. */
  runStartTsUtc?: string | null;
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
  { theme, width, overlay, events, runStartTsUtc, drawsZoomSlider = true }: RunTimeSeriesOptionInput
): RunTimeSeriesOption {
  const axisColor = theme.axis;
  const gridColor = theme.grid;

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
    data.variables.map((variable, index) => [variable.variable_name, seriesColorFor(index, theme)])
  );
  // Keyed by the name the series is drawn under, which is how the tooltip gets
  // back from an ECharts entry to the unit its number is in.
  const unitBySeriesName = new Map(
    data.variables.map((variable) => [
      formatMetricLabel(variable.variable_display_name, variable.unit),
      variable.unit ?? null,
    ])
  );

  // With one axis there is nothing to tell apart, so it keeps the neutral axis
  // line it shipped with. It does gain a name -- that much is the point of the
  // change -- and markers when it is short enough.
  const multiAxis = visible.axes.length > 1;

  const yAxis = visible.axes.map((axis, index) => ({
    ...baseValueAxis(),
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

  const variableSeries = buildRunTimeSeriesSeries(data, theme, visible, overlay);
  // The events go on a series of their own rather than on whichever curve is
  // drawn first. A markLine is a property of the series carrying it, so hanging
  // it on `series[0]` made the run's process context disappear the moment a
  // reader muted that one variable from the legend -- the legend hides a series
  // without rebuilding the option, so nothing moved the markers on. Appended
  // last, which also draws the verticals over the curves rather than under them.
  const eventSeries = runEventAnnotationSeries(
    runEventMarkers(data, events, runStartTsUtc),
    theme
  );
  const series = eventSeries ? [...variableSeries, eventSeries] : variableSeries;

  return {
    animation: CHART_ANIMATION,
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      formatter: (params: unknown) =>
        formatRunTooltip(params as RunTooltipEntry | RunTooltipEntry[], unitBySeriesName),
      textStyle: { color: theme.foreground },
      backgroundColor: theme.card,
      borderColor: theme.grid,
      borderWidth: 1,
    },
    legend: {
      type: 'scroll',
      top: 0,
      textStyle: { color: theme.foreground },
      // Named explicitly rather than left to ECharts' "one entry per series":
      // the event annotation series is a series so its markLine has a coordinate
      // system, not a thing to switch on and off, and an "__fermplot_run_events__"
      // entry in the legend would be both meaningless and clickable. `selected`
      // is untouched, so the variable entries keep their own toggle state.
      data: variableSeries.map((entry) => entry.name),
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
    // Deliberately no colour in either unit below. A media unit is merged when
    // its query starts matching and is not re-applied by a later setOption, so a
    // colour set here outlives the theme it was read in: toggling to light left
    // the legend in the dark theme's foreground until a reload. Colour lives on
    // the legend itself, which every rebuild replaces.
    //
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
      ...baseValueAxis(),
      name: 'Time (h)',
      nameLocation: 'middle',
      nameGap: 30,
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      axisLabel: { color: axisColor },
      nameTextStyle: { color: axisColor },
    },
    yAxis,
    series,
  };
}
