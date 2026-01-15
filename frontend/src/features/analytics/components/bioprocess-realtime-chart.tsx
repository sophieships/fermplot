'use client';
import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  TitleComponent,
  ToolboxComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useTheme } from 'next-themes';
import { useBioprocessData } from '../hooks/use-bioprocess-data';

echarts.use([
  TitleComponent,
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  LineChart,
  ScatterChart,
  CanvasRenderer,
]);

interface BioprocessRealtimeChartProps {
  fileId: string;
}

export function BioprocessRealtimeChart({ fileId }: BioprocessRealtimeChartProps) {
  const { data, loading, error, getKeyVariables } = useBioprocessData(fileId);
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';

  const theme = {
    background: isDark ? '#18181b' : '#fff',
    axis: isDark ? '#e5e7eb' : '#333',
    grid: isDark ? '#27272a' : '#e5e7eb',
    tooltip: {
      background: isDark ? '#1f2937' : '#ffffff',
      border: isDark ? '#374151' : '#e5e7eb',
    },
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-[500px] bg-card rounded-lg">
        <div className="text-center">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary mx-auto mb-2"></div>
          <p className="text-muted-foreground">Loading bioprocess data...</p>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex items-center justify-center h-[500px] bg-card rounded-lg border border-destructive/20">
        <div className="text-center">
          <p className="text-destructive font-medium mb-2">Failed to load data</p>
          <p className="text-sm text-muted-foreground">{error}</p>
          <p className="text-xs text-muted-foreground mt-2">
            Make sure the backend server is running on localhost:8000
          </p>
        </div>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="flex items-center justify-center h-[500px] bg-card rounded-lg">
        <p className="text-muted-foreground">No data available</p>
      </div>
    );
  }

  type ESeries = Record<string, unknown>;
  const series: ESeries[] = [];
  const yAxis: Record<string, unknown>[] = [];
  const colors = [
    '#3b82f6',
    '#ef4444',
    '#22c55e',
    '#f59e0b',
    '#8b5cf6',
    '#06b6d4',
    '#f97316',
    '#84cc16',
  ];

  let colorIndex = 0;
  const keyVars = getKeyVariables();

  let leftAxisCount = 0;
  let rightAxisCount = 0;

  function getOffsetForPosition(position: 'left' | 'right'): number {
    const step = 60;
    const offset = position === 'left' ? leftAxisCount * step : rightAxisCount * step;
    if (position === 'left') {
      leftAxisCount += 1;
    } else {
      rightAxisCount += 1;
    }
    return offset;
  }

  function createYAxis(name: string, formatter: string, showSplitLine: boolean) {
    const position: 'left' | 'right' = leftAxisCount <= rightAxisCount ? 'left' : 'right';
    return {
      type: 'value',
      name,
      position,
      offset: getOffsetForPosition(position),
      nameGap: 30,
      axisLabel: { formatter, color: theme.axis, margin: 12 },
      nameTextStyle: { color: theme.axis },
      axisLine: { lineStyle: { color: theme.axis } },
      splitLine: showSplitLine ? { lineStyle: { color: theme.grid } } : { show: false },
    };
  }

  if (keyVars.od600) {
    const od600Data = keyVars.od600.times.map((t, i) => [t, keyVars.od600?.values[i]]);
    series.push({
      name: keyVars.od600.variable_display_name,
      type: 'scatter',
      data: od600Data.filter(([, value]) => value !== null),
      yAxisIndex: yAxis.length,
      symbolSize: 6,
      itemStyle: { color: colors[colorIndex % colors.length] },
    });
    // OD600 always starts on left axis
    yAxis.push({
      type: 'value',
      name: keyVars.od600.variable_display_name,
      position: 'left',
      offset: getOffsetForPosition('left'),
      nameGap: 30,
      axisLabel: { formatter: '{value}', color: theme.axis, margin: 12 },
      nameTextStyle: { color: theme.axis },
      axisLine: { lineStyle: { color: theme.axis } },
      splitLine: { lineStyle: { color: theme.grid } },
    });
    colorIndex++;
  }

  if (keyVars.doPercent) {
    const doData = keyVars.doPercent.times.map((t, i) => [t, keyVars.doPercent?.values[i]]);
    series.push({
      name: keyVars.doPercent.variable_display_name,
      type: 'line',
      data: doData,
      yAxisIndex: yAxis.length,
      connectNulls: true,
      lineStyle: { width: 2 },
      itemStyle: { color: colors[colorIndex % colors.length] },
    });
    yAxis.push(createYAxis(keyVars.doPercent.variable_display_name, '{value}%', true));
    colorIndex++;
  }

  if (keyVars.ph && keyVars.ph !== keyVars.doPercent) {
    const phData = keyVars.ph.times.map((t, i) => [t, keyVars.ph?.values[i]]);
    series.push({
      name: keyVars.ph.variable_display_name,
      type: 'line',
      data: phData,
      yAxisIndex: yAxis.length,
      connectNulls: true,
      lineStyle: { width: 1.5 },
      itemStyle: { color: colors[colorIndex % colors.length] },
    });
    yAxis.push(createYAxis(keyVars.ph.variable_display_name, '{value}', false));
    colorIndex++;
  }

  if (
    keyVars.temperature &&
    keyVars.temperature !== keyVars.ph &&
    keyVars.temperature !== keyVars.doPercent
  ) {
    const tempData = keyVars.temperature.times.map((t, i) => [t, keyVars.temperature?.values[i]]);
    series.push({
      name: keyVars.temperature.variable_display_name,
      type: 'line',
      data: tempData,
      yAxisIndex: yAxis.length,
      connectNulls: true,
      lineStyle: { width: 1.5 },
      itemStyle: { color: colors[colorIndex % colors.length] },
    });
    const formatter = keyVars.temperature.unit ? `{value}${keyVars.temperature.unit}` : '{value}';
    yAxis.push(createYAxis(keyVars.temperature.variable_display_name, formatter, false));
  }

  if (series.length === 0) {
    const autoCandidates = (data.variables || []).filter(
      (v) =>
        (v.times?.length || 0) > 0 &&
        v.values?.some((val) => val !== null && typeof val === 'number')
    );
    autoCandidates.slice(0, 3).forEach((v) => {
      const pts = v.times.map((t, i) => [t, v.values[i] as number | null]);
      series.push({
        name: v.variable_display_name,
        type: 'line',
        data: pts,
        yAxisIndex: yAxis.length,
        connectNulls: true,
        lineStyle: { width: 1.5 },
        itemStyle: { color: colors[colorIndex % colors.length] },
      });
      yAxis.push(createYAxis(v.variable_display_name, '{value}', false));
      colorIndex++;
    });
  }

  if (series.length === 0 || yAxis.length === 0) {
    return (
      <div className="flex items-center justify-center h-[360px] bg-card rounded-lg border">
        <div className="text-center px-4">
          <p className="text-sm text-muted-foreground mb-1">No plottable variables detected</p>
          <p className="text-xs text-muted-foreground">
            Upload a dataset containing OD 600, DO (%), pH, Temperature, or similar variables.
          </p>
        </div>
      </div>
    );
  }

  const leftAxesCount = yAxis.filter((ax) => ax.position === 'left').length;
  const rightAxesCount = yAxis.filter((ax) => ax.position === 'right').length;
  const gridLeft = `${10 + Math.max(0, leftAxesCount - 1) * 7}%`;
  const gridRight = `${10 + Math.max(0, rightAxesCount - 1) * 7}%`;

  type TooltipParam = {
    axisValue: number;
    value: [number, number | null];
    marker: string;
    seriesName: string;
  };

  const chartOption = {
    backgroundColor: theme.background,
    title: {
      text: `Real-time Analysis: ${data.filename}`,
      left: 'center',
      textStyle: { color: theme.axis, fontSize: 16, fontWeight: 'bold' },
      subtext: `${data.variables.length} variables, ${data.unified_time.length} time points`,
      subtextStyle: { color: theme.axis, fontSize: 12 },
    },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross', crossStyle: { color: theme.axis } },
      backgroundColor: theme.tooltip.background,
      borderColor: theme.tooltip.border,
      textStyle: { color: theme.axis },
      formatter: (params: TooltipParam[]) => {
        let tooltip = `<strong>Time: ${params[0]?.axisValue?.toFixed(2)}h</strong><br/>`;
        for (const param of params) {
          const value = param.value[1];
          if (value !== null && value !== undefined) {
            tooltip += `${param.marker} ${param.seriesName}: ${value.toFixed(3)}<br/>`;
          }
        }
        return tooltip;
      },
    },
    legend: {
      bottom: 10,
      textStyle: { color: theme.axis },
      data: series.map((s) => s.name),
    },
    grid: {
      left: gridLeft,
      right: gridRight,
      top: '20%',
      bottom: '15%',
      containLabel: false,
    },
    xAxis: {
      type: 'value',
      name: 'Time (h)',
      nameLocation: 'middle',
      nameGap: 25,
      nameTextStyle: { color: theme.axis },
      axisLabel: { formatter: '{value}h', color: theme.axis },
      axisLine: { lineStyle: { color: theme.axis } },
      splitLine: { lineStyle: { color: theme.grid } },
      min: Math.max(0, Math.min(...data.unified_time) - 1),
    },
    yAxis,
    series,
    dataZoom: [
      { type: 'inside', start: 0, end: 100, filterMode: 'none' },
      {
        type: 'slider',
        start: 0,
        end: 100,
        height: 20,
        bottom: 40,
        filterMode: 'none',
        handleStyle: { color: colors[0] },
        textStyle: { color: theme.axis },
      },
    ],
    toolbox: {
      feature: {
        dataZoom: { yAxisIndex: 'none' },
        restore: {},
        saveAsImage: { backgroundColor: theme.background },
      },
      iconStyle: { borderColor: theme.axis },
      emphasis: { iconStyle: { borderColor: colors[0] } },
    },
  };

  return (
    <div className="w-full">
      <ReactEChartsCore
        echarts={echarts}
        option={chartOption}
        style={{ height: '500px', width: '100%' }}
        opts={{ renderer: 'canvas' }}
      />

      <div className="mt-4 p-3 bg-muted/50 rounded-md text-sm">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-xs">
          <div>
            <span className="text-muted-foreground">File:</span>
            <div className="font-mono">{data.filename}</div>
          </div>
          <div>
            <span className="text-muted-foreground">Variables:</span>
            <div className="font-mono">{data.variables.length}</div>
          </div>
          <div>
            <span className="text-muted-foreground">Time Points:</span>
            <div className="font-mono">{data.unified_time.length}</div>
          </div>
          <div>
            <span className="text-muted-foreground">Duration:</span>
            <div className="font-mono">
              {data.unified_time.length > 0
                ? `${(Math.max(...data.unified_time) - Math.min(...data.unified_time)).toFixed(1)}h`
                : 'N/A'}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
