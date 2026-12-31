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
import { useMemo } from 'react';
import { EChart } from '@/components/charts/echart';
import { FigureButton } from '@/components/charts/figure-menu';
import { useChartTheme } from '@/lib/chart-theme';
import { artifactChartOption } from '@/lib/render/artifact-chart-option';
import type { EvidenceRenderOptions, RenderChart } from '@/lib/render/artifact-rendering';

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

export default function ArtifactChartCanvas({
  chart,
  render,
}: {
  chart: RenderChart;
  render: EvidenceRenderOptions;
}) {
  const theme = useChartTheme();
  const option = useMemo(
    () => artifactChartOption(chart, { ...render, theme }),
    [chart, render, theme]
  );
  return (
    <>
      <FigureButton
        read={() => ({ name: chart.metricLabel, panels: [{ title: chart.metricLabel, option }] })}
      />
      <EChart
        echarts={echarts}
        option={option}
        notMerge
        style={{ height: render.height, width: '100%' }}
        opts={{ renderer: 'canvas' }}
      />
    </>
  );
}
