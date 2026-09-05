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
import {
  buildMetricPanelOption,
  type MetricPanelFlaggedPoint,
  type MetricPanelInput,
  type MetricPanelSeriesInput,
} from './metric-panel-option';
import { buildRunTimeSeriesOption } from './run-time-series-option';
import type { RunAssayOverlay } from './run-time-series-options';

// Must stay a superset of what `run-time-series-chart.tsx` installs, or the export drops
// a component with only a console note. `echarts.init`, not the React wrapper: nothing to
// mount, and `echarts-render-props.test.ts` counts source files naming that wrapper.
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

// Verbatim from the legacy Dash export; #466 keeps the size for the report templates.
export const EXPORT_WIDTH_PX = 1200;
export const EXPORT_HEIGHT_PX = 400;

export const EXPORT_PIXEL_RATIO = 2;

export type RunChartExportFormat = 'svg' | 'png';

export interface ExportRunChartInput {
  data: RunDataResponse;
  layout: PlotLayout;
  format: RunChartExportFormat;
  runName: string;
  overlay?: RunAssayOverlay;
  events?: readonly RunEventSummary[];
}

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

// Revoking the object URL in the same task as `click()` aborts the download on some browsers.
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

/** Download the run chart as a 1200x400 light-themed SVG or PNG, rendered offscreen at full range. */
export function exportRunChart({
  data,
  layout,
  format,
  runName,
  overlay,
  events,
}: ExportRunChartInput): void {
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
        drawsZoomSlider: false,
      }),
      // `renderToSVGString` and `getDataURL` read the instant setOption returns; an
      // animating chart is captured mid-transition.
      animation: false,
      backgroundColor: theme.card,
      // Overridden rather than omitted: the builder always declares both.
      toolbox: { show: false },
      dataZoom: [],
    });

    if (format === 'svg') {
      const url = URL.createObjectURL(
        new Blob([chart.renderToSVGString()], { type: 'image/svg+xml' })
      );
      // Scheduled before the click so the URL is released even if the click throws.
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

export const PANEL_EXPORT_WIDTH_PX = 900;
export const PANEL_EXPORT_HEIGHT_PX = 420;

type ExportMetricPanelSeries = MetricPanelSeriesInput & {
  flaggedPoints: readonly MetricPanelFlaggedPoint[];
};

export interface ExportMetricPanelInput {
  // `flaggedPoints` is required on the curve or on every series: an export that omits it
  // draws suspect and invalidated points as ordinary data, which the quality display
  // defaults in `docs/contracts/run-data.md` forbid.
  chart: Omit<MetricPanelInput, 'theme' | 'plotWidthPx' | 'flaggedPoints' | 'series'> &
    (
      | { flaggedPoints: readonly MetricPanelFlaggedPoint[]; series?: undefined }
      | { flaggedPoints?: undefined; series: readonly ExportMetricPanelSeries[] }
    );
  runName: string;
}

/** Download one panel as a 900x420 light-themed PNG, rendered offscreen at full range. */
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
