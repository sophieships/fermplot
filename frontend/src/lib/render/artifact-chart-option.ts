import {
  buildMetricPanelOption,
  type MetricPanelInput,
  type MetricPanelOption,
  PANEL_WIDTH,
} from '@/components/charts/metric-panel-option';
import type { RenderChart, RenderOptions } from './artifact-rendering';

/**
 * The ECharts option for one artifact chart. Every formatter and style below is a code
 * constant; the payload reaches the option only as series data, axis numbers and names,
 * so no stored string is ever evaluated.
 */
export function artifactChartOption(
  chart: RenderChart,
  options: RenderOptions
): MetricPanelOption {
  const input: MetricPanelInput = {
    metricName: chart.metricName,
    unit: chart.unit,
    flaggedPoints: [],
    series: chart.series.map((series) => ({
      key: series.seriesId,
      name: series.name,
      slot: series.slot,
      points: series.points,
      gapSpans: series.gapSpans,
      flaggedPoints: series.flaggedPoints,
    })),
    events: [],
    eventBands: chart.eventBands,
    phaseBands: chart.phaseBands,
    productionBand: null,
    xDomain: chart.xDomain,
    plotWidthPx: Math.max(options.width, PANEL_WIDTH),
    xMode: chart.xMode,
    xAxisName: chart.xAxisLabel,
    clockOriginMs: chart.clockOriginMs,
    clock: { locale: options.locale, timeZone: options.timeZone },
    theme: options.theme,
  };
  return buildMetricPanelOption(input);
}
