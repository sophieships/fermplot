import { CustomChart, LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { lightChartTheme } from '@/lib/chart-theme';
import { downloadFile } from '@/lib/download';
import { pngWithProvenance, type ScientificProvenance } from './chart-export-provenance';
import {
  buildMetricPanelOption,
  type MetricPanelExtraSeries,
  type MetricPanelInput,
} from './metric-panel-option';

// Must stay a superset of what `metric-panel.tsx` installs, or the export drops a
// component with only a console note. `echarts.init`, not the React wrapper: nothing to
// mount.
echarts.use([
  TooltipComponent,
  GridComponent,
  DataZoomComponent,
  MarkLineComponent,
  MarkAreaComponent,
  CustomChart,
  LineChart,
  ScatterChart,
  CanvasRenderer,
]);

const EXPORT_PIXEL_RATIO = 2;

function slug(runName: string): string {
  return (
    runName
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'run'
  );
}

const PANEL_EXPORT_WIDTH_PX = 900;
const PANEL_EXPORT_HEIGHT_PX = 420;

export interface ExportMetricPanelInput {
  // `MetricPanelInput` requires `flaggedPoints` on the curve and on every series: an export
  // that omits it draws suspect and invalidated points as ordinary data, which the quality
  // display defaults in `docs/contracts/run-data.md` forbid.
  chart: Omit<MetricPanelInput, 'theme'>;
  extraSeries?: MetricPanelExtraSeries;
  provenance?: ScientificProvenance;
  runName: string;
}

/** Download one panel as a 900x420 light-themed PNG, rendered offscreen at full range. */
export function exportMetricPanelChart({
  chart,
  extraSeries,
  runName,
  provenance,
}: ExportMetricPanelInput): void {
  const theme = lightChartTheme();
  const container = document.createElement('div');
  const instance = echarts.init(container, undefined, {
    renderer: 'canvas',
    width: PANEL_EXPORT_WIDTH_PX,
    height: PANEL_EXPORT_HEIGHT_PX,
  });

  try {
    instance.setOption({
      ...buildMetricPanelOption({ ...chart, theme }, extraSeries),
      animation: false,
      backgroundColor: theme.card,
      dataZoom: [],
    });
    const png = instance.getDataURL({
      type: 'png',
      pixelRatio: EXPORT_PIXEL_RATIO,
      backgroundColor: theme.card,
    });
    downloadFile(
      provenance ? pngWithProvenance(png, provenance) : png,
      `${slug(runName)}-${slug(chart.metricName)}-${new Date().toISOString().slice(0, 10)}.png`
    );
  } finally {
    instance.dispose();
  }
}
