import type { CustomSeriesOption, LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import { flaggedPointSeries } from '@/components/charts/flagged-markers';
import { isolatedPointSeries } from '@/components/charts/isolated-point-markers';
import {
  type MetricPanelExtraSeries,
  panelSlotColor,
} from '@/components/charts/metric-panel-option';
import { seriesLineDash } from '@/components/charts/panel-style';
import { baseSeries, CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import type { CohortPanel, CohortPlot } from './compare-cohort';

type ChartLayer = LineSeriesOption | ScatterSeriesOption | CustomSeriesOption;

export function renderBand(color: string, faded: boolean): CustomSeriesOption['renderItem'] {
  return ({ dataIndexInside: start, dataInsideLength }, api) => {
    // ECharts indexes the visible rows after zoom. Draw one polygon per continuous
    // interval so there are no seams and no fill across a missing or single-run point.
    const available = (index: number) => Number.isFinite(api.value(1, index));
    if (!available(start) || (start > 0 && available(start - 1))) return;
    const upper: number[][] = [];
    const lower: number[][] = [];
    for (let i = start; i < dataInsideLength && available(i); i++) {
      const hours = api.value(0, i);
      upper.push(api.coord([hours, api.value(2, i)]));
      lower.push(api.coord([hours, api.value(1, i)]));
    }
    if (upper.length === 1) {
      return {
        type: 'polyline',
        shape: { points: [upper[0], lower[0]] },
        style: { stroke: color, lineWidth: 3, opacity: faded ? 0.05 : 0.32 },
      };
    }
    return {
      type: 'polygon',
      shape: { points: [...upper, ...lower.reverse()] },
      style: { fill: color, opacity: faded ? 0.025 : 0.16 },
    };
  };
}

export function treatmentChartSeries(
  panel: CohortPlot,
  theme: ChartTheme,
  dimmed: (runId: string, index: number) => boolean | undefined,
  yAxisIndex = 0,
  metricDash?: number[] | null
): ChartLayer[] {
  const layers: ChartLayer[] = [];
  panel.series.forEach(({ treatment, slot, dash, runId, seriesId, seriesName }, index) => {
    if (!treatment) return;
    const color = panelSlotColor(slot, theme);
    const faded = !!dimmed(runId, index);
    const opacity = faded ? 0.05 : 0.32;
    const shared = {
      yAxisIndex,
      silent: true,
      animation: CHART_ANIMATION,
      tooltip: { show: false },
    };
    for (const member of treatment.members) {
      const name = `${member.name} — ${panel.name}`;
      const id = JSON.stringify([seriesId, member.id]);
      layers.push({
        ...shared,
        ...baseSeries(),
        id,
        name,
        type: 'line',
        z: 0,
        data: member.points,
        showSymbol: false,
        symbol: 'none',
        emphasis: { disabled: true },
        lineStyle: {
          color,
          width: 1,
          opacity,
          type: (metricDash === undefined ? seriesLineDash(dash) : metricDash) ?? 'solid',
        },
      });
      const markers = [
        ...isolatedPointSeries(member.points, { name, color }, member.flaggedPoints),
        ...flaggedPointSeries(name, member.flaggedPoints, color, id),
      ];
      for (const marker of markers) {
        layers.push({ ...marker, ...shared, z: 0, itemStyle: { ...marker.itemStyle, opacity } });
      }
    }
    if (treatment.band.some(([, low]) => low !== null)) {
      layers.push({
        ...shared,
        id: `band:${seriesId}`,
        name: `${seriesName} — ${panel.name} spread`,
        type: 'custom',
        z: 1,
        clip: true,
        encode: { x: 0, y: [1, 2] },
        data: treatment.band,
        renderItem: renderBand(color, faded),
      });
    }
  });
  return layers;
}

/** The spread and individual runs drawn over a treatment panel's means, on screen and in its PNG. */
export function treatmentPanelLayers(panel: CohortPanel): MetricPanelExtraSeries | undefined {
  if (!panel.treatment) return undefined;
  return ({ theme, series }) =>
    treatmentChartSeries(panel, theme, (_, index) => series?.[index].dimmed);
}
