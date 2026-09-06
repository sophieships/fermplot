'use client';

import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useMemo } from 'react';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { useChartTheme } from '@/lib/chart-theme';
import { artifactChartOption } from '@/lib/render/artifact-chart-option';
import type { RenderChart } from '@/lib/render/artifact-rendering';

echarts.use([
  TooltipComponent,
  GridComponent,
  DataZoomComponent,
  MarkLineComponent,
  MarkAreaComponent,
  LineChart,
  ScatterChart,
  CanvasRenderer,
]);

export default function ArtifactChartCanvas({
  chart,
  width,
  locale,
  profile,
}: {
  chart: RenderChart;
  width: number;
  locale: string;
  profile: string;
}) {
  const theme = useChartTheme();
  const option = useMemo(
    () =>
      artifactChartOption(chart, {
        width,
        height: PANEL_CHART_HEIGHT_PX,
        theme,
        locale,
        profile,
      }),
    [chart, locale, profile, theme, width]
  );
  return (
    <ReactEChartsCore
      echarts={echarts}
      option={option}
      notMerge
      style={{ height: PANEL_CHART_HEIGHT_PX, width: '100%' }}
      opts={{ renderer: 'canvas' }}
    />
  );
}
