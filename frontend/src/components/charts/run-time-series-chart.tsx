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

  const layout = defaultAxisAssignment(data.variables);
  // Only a multi-axis layout spends the width. Measuring a single-axis run
  // would rebuild the option on every resize frame -- and `notMerge` rebuilds
  // reset the user's zoom -- for a value the option then ignores.
  const needsWidth = layout.axes.length > 1;

  // The gutter the right-hand axes are offset into is a pixel budget, so the
  // layout needs the real container width; until it arrives the engine falls
  // back to the legacy no-width constants.
  useEffect(() => {
    const element = containerRef.current;
    if (!element || !needsWidth) return;

    const observer = new ResizeObserver(([entry]) => {
      // A collapsed or hidden container reports 0, which is "not measured yet"
      // rather than "no room"; rounding keeps sub-pixel jitter from rebuilding.
      const measured = Math.round(entry?.contentRect.width ?? 0);
      if (measured > 0) setWidth(measured);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [needsWidth]);

  const overlay: RunAssayOverlay | undefined =
    assayResults && assayResults.length > 0
      ? { results: assayResults, samples: samples ?? [] }
      : undefined;

  const option = hasRunTimeSeriesPoints(data)
    ? buildRunTimeSeriesOption(data, layout, {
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
