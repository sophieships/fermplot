'use client';

import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  ToolboxComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useTheme } from 'next-themes';
import { useEffect, useRef, useState } from 'react';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { defaultAxisAssignment } from './run-time-series-layout';
import { buildRunTimeSeriesOption } from './run-time-series-option';
import { hasRunTimeSeriesPoints, type RunAssayOverlay } from './run-time-series-options';

echarts.use([
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  LineChart,
  ScatterChart,
  CanvasRenderer,
]);

interface RunTimeSeriesChartProps {
  data: RunDataResponse;
  assayResults?: AssayResultRead[];
  samples?: SampleRead[];
}

export function RunTimeSeriesChart({ data, assayResults, samples }: RunTimeSeriesChartProps) {
  const { resolvedTheme } = useTheme();
  const containerRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState<number | null>(null);

  // The gutter the right-hand axes are offset into is a pixel budget, so the
  // layout needs the real container width; until it arrives the engine falls
  // back to the legacy no-width constants.
  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;

    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(entry.contentRect.width);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const overlay: RunAssayOverlay | undefined =
    assayResults && assayResults.length > 0
      ? { results: assayResults, samples: samples ?? [] }
      : undefined;

  const option = hasRunTimeSeriesPoints(data)
    ? buildRunTimeSeriesOption(data, defaultAxisAssignment(data.variables), {
        isDark: resolvedTheme === 'dark',
        width,
        overlay,
      })
    : null;

  return (
    <div ref={containerRef}>
      {option ? (
        <ReactEChartsCore
          echarts={echarts}
          option={option}
          notMerge={true}
          style={{ height: 450, width: '100%' }}
        />
      ) : (
        <div className="flex items-center justify-center py-16 text-muted-foreground">
          No data points available for this run.
        </div>
      )}
    </div>
  );
}
