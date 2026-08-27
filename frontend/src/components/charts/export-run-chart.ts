import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  ToolboxComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer, SVGRenderer } from 'echarts/renderers';
import { lightChartTheme } from '@/lib/chart-theme';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';
import { buildMetricPanelOption, type MetricPanelInput } from './metric-panel-option';
import { buildRunTimeSeriesOption } from './run-time-series-option';
import type { RunAssayOverlay } from './run-time-series-options';

// Must stay a superset of what `run-time-series-chart.tsx` installs: both feed
// the same option builder, so a component added there and not here is dropped
// from the export with nothing but a console note. echarts.use() is
// process-wide and idempotent, so the two registrations coexist.
//
// Deliberately `echarts.init` and not the React wrapper: an offscreen render has
// no component to mount. `__tests__/echarts-render-props.test.ts` pins the number
// of non-test files whose *source text* contains that wrapper's export name (see
// that test for the current count), so writing the identifier here -- comment
// included -- trips it.
echarts.use([
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  MarkLineComponent,
  MarkAreaComponent,
  LineChart,
  ScatterChart,
  CanvasRenderer,
  SVGRenderer,
]);

/**
 * Publication canvas, in px. Verbatim from the legacy Dash app's
 * `toImageButtonOptions` (`archive/fermplot/app/src/update_graph/graph_config.py:7-13`);
 * #466 keeps the size so figures still drop into the report templates built
 * around the old export.
 */
export const EXPORT_WIDTH_PX = 1200;
export const EXPORT_HEIGHT_PX = 400;

/** PNG is rasterised, so it ships at 2x -- 2400x800 -- to survive print. */
export const EXPORT_PIXEL_RATIO = 2;

/**
 * Publication output is white-backed and light-themed whatever the UI is set to:
 * a dark-theme figure pasted into a report is unreadable, and the on-screen
 * chart's `transparent` background would leave a PNG with none at all. The
 * background is the light `--card` token -- the surface the chart is drawn on in
 * the app -- so the figure and the app cannot drift apart.
 */

export type RunChartExportFormat = 'svg' | 'png';

export interface ExportRunChartInput {
  data: RunDataResponse;
  layout: PlotLayout;
  format: RunChartExportFormat;
  /** Names the downloaded file; slugged, so any run name is safe to pass. */
  runName: string;
  /** The assay scatter the mounted chart draws. Omitted, the export loses it. */
  overlay?: RunAssayOverlay;
  /** The event markers the mounted chart draws, for the same reason. */
  events?: readonly RunEventSummary[];
  runStartTsUtc?: string | null;
}

/**
 * Lowercase ASCII-and-dashes, so the filename survives every OS the app runs on;
 * a name with no ASCII left to keep falls back to `run`.
 */
function slug(runName: string): string {
  return (
    runName
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'run'
  );
}

function exportFilename(runName: string, format: RunChartExportFormat): string {
  return `${slug(runName)}-${new Date().toISOString().slice(0, 10)}.${format}`;
}

/**
 * Grace period before an object URL is released, in ms.
 *
 * `click()` returns before the browser has necessarily read the blob, and a URL
 * revoked in the same task aborts the download outright on some browsers. A
 * later task is late enough to be safe and early enough that a few MB of SVG is
 * not held for the life of the page.
 */
const OBJECT_URL_GRACE_MS = 1000;

function triggerDownload(href: string, filename: string): void {
  const link = document.createElement('a');
  link.href = href;
  link.download = filename;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
  }
}

/**
 * Download the run chart as a publication-sized SVG or PNG.
 *
 * Renders offscreen rather than reusing the mounted chart: the export is a fixed
 * 1200x400 in light theme, which is neither the on-screen size nor necessarily
 * the on-screen theme, and `buildRunTimeSeriesOption` is pure so a second render
 * costs only the detached instance disposed below.
 *
 * That the figure is rebuilt from `data` also means it is exported at full range
 * -- an on-screen dataZoom is a reading aid, not part of the layout.
 */
export function exportRunChart({
  data,
  layout,
  format,
  runName,
  overlay,
  events,
  runStartTsUtc,
}: ExportRunChartInput): void {
  // One read for the whole export: the figure and its background have to come
  // from the same snapshot of the tokens.
  const theme = lightChartTheme();
  const container = document.createElement('div');
  const chart = echarts.init(container, undefined, {
    renderer: format === 'svg' ? 'svg' : 'canvas',
    width: EXPORT_WIDTH_PX,
    height: EXPORT_HEIGHT_PX,
  });

  try {
    chart.setOption({
      ...buildRunTimeSeriesOption(data, layout, {
        theme,
        width: EXPORT_WIDTH_PX,
        overlay,
        events,
        runStartTsUtc,
        // No slider on a published figure, and so no band reserved to clear one:
        // asking for it here is what keeps those two together.
        drawsZoomSlider: false,
      }),
      // `renderToSVGString` and `getDataURL` both read the instant setOption
      // returns, so an animating chart would be captured mid-transition. The
      // builder already sets this (rule 1); restated because the capture is the
      // one place where it would be silently wrong.
      animation: false,
      backgroundColor: theme.card,
      // Interaction chrome, not figure: a save icon and a wheel-zoom binding baked
      // into a published plot are noise. Overridden off rather than omitted -- the
      // option is spread from the shared builder, which always declares both. The
      // slider is gone a step earlier, with the space it would have needed.
      toolbox: { show: false },
      dataZoom: [],
    });

    if (format === 'svg') {
      const url = URL.createObjectURL(
        new Blob([chart.renderToSVGString()], { type: 'image/svg+xml' })
      );
      // Scheduled before the click, so the URL is released even if the click
      // throws; a timer cannot run before the synchronous download it follows.
      setTimeout(() => URL.revokeObjectURL(url), OBJECT_URL_GRACE_MS);
      triggerDownload(url, exportFilename(runName, format));
      return;
    }

    triggerDownload(
      chart.getDataURL({
        type: 'png',
        pixelRatio: EXPORT_PIXEL_RATIO,
        backgroundColor: theme.card,
      }),
      exportFilename(runName, format)
    );
  } finally {
    chart.dispose();
  }
}

/** Publication canvas for one panel: the same 2x PNG, in the panel's own aspect. */
export const PANEL_EXPORT_WIDTH_PX = 900;
export const PANEL_EXPORT_HEIGHT_PX = 420;

export interface ExportMetricPanelInput {
  /** The same input the on-screen panel builds its option from, minus the screen's theme. */
  chart: Omit<MetricPanelInput, 'theme' | 'plotWidthPx'>;
  /** Names the downloaded file alongside the metric. */
  runName: string;
}

/**
 * Download one panel as a publication-sized PNG.
 *
 * The same path as {@link exportRunChart}: an offscreen instance, the light tokens
 * whatever the UI is set to, `--card` behind it, and the option rebuilt from the data —
 * so a panel exported while the grid is zoomed is still the whole run.
 *
 * Bigger than the 313x150 on screen, because a figure in a report is read at its own size
 * and a 2x capture of a thumbnail is a thumbnail.
 */
export function exportMetricPanelChart({ chart, runName }: ExportMetricPanelInput): void {
  const theme = lightChartTheme();
  const container = document.createElement('div');
  const instance = echarts.init(container, undefined, {
    renderer: 'canvas',
    width: PANEL_EXPORT_WIDTH_PX,
    height: PANEL_EXPORT_HEIGHT_PX,
  });

  try {
    instance.setOption({
      ...buildMetricPanelOption({ ...chart, theme, plotWidthPx: PANEL_EXPORT_WIDTH_PX }),
      animation: false,
      backgroundColor: theme.card,
      // A wheel binding baked into a published figure is noise.
      dataZoom: [],
    });
    triggerDownload(
      instance.getDataURL({
        type: 'png',
        pixelRatio: EXPORT_PIXEL_RATIO,
        backgroundColor: theme.card,
      }),
      `${slug(runName)}-${slug(chart.metricName)}-${new Date().toISOString().slice(0, 10)}.png`
    );
  } finally {
    instance.dispose();
  }
}
