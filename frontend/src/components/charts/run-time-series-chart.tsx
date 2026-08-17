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
import { useIsMobile } from '@/hooks/use-mobile';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { drawnAxes } from './run-time-series-layout';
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

/**
 * Width granularity, in px.
 *
 * Once the grid margins are a function of the measured width, an un-stepped
 * observer rebuilds the option on every frame of a window drag and resets the
 * user's zoom each time. Flooring to a step makes a drag cost one
 * rebuild per step and small movements cost none; flooring rather than rounding
 * keeps the layout budgeting for no more width than the canvas actually has.
 */
const WIDTH_STEP_PX = 50;

/**
 * Canvas height, in px.
 *
 * 450 is what this shipped with and what a desktop column has room for. On a
 * 390x844 phone it costs more than half the viewport, leaving the tab strip and
 * the plot builder above it fighting for the rest; 300 keeps the plot legible
 * and the rest of the tab in reach.
 *
 * Swapped in JS rather than by a Tailwind height, because ECharts sizes its
 * canvas from the element it was handed and only re-reads it on resize. The
 * swap costs no zoom: `echarts-for-react` compares `style` separately from
 * `option` and answers a style change with `resize()`, not a notMerge
 * `setOption` (`lib/core.js:51-56`).
 */
const CHART_HEIGHT_PX = 450;
const CHART_HEIGHT_MOBILE_PX = 300;

interface RunTimeSeriesChartProps {
  data: RunDataResponse;
  /** Which variables go on which axis; owned by the caller so it can be remembered. */
  layout: PlotLayout;
  assayResults?: AssayResultRead[];
  samples?: SampleRead[];
}

export function RunTimeSeriesChart({
  data,
  layout,
  assayResults,
  samples,
}: RunTimeSeriesChartProps) {
  const { resolvedTheme } = useTheme();
  const isMobile = useIsMobile();
  const containerRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState<number | null>(null);

  // A width the option spends costs the user their zoom: echarts-for-react
  // deep-compares the option and calls setOption with notMerge, which snaps
  // dataZoom back to 0-100%. A single axis has no gutter to size and no
  // right-hand axis to place, so measuring it would trade the zoom away for
  // margins that barely move -- only the name reserve, which is constant above
  // a 240px container.
  //
  // Counted the way the option builder draws them, not the way the layout
  // stores them: hiding every variable but one leaves a single-axis chart.
  const needsWidth = drawnAxes(layout).length > 1;

  // The gutter the right-hand axes are offset into is a pixel budget, so the
  // layout needs the real container width; until it arrives the engine falls
  // back to the legacy no-width constants.
  useEffect(() => {
    const element = containerRef.current;
    if (!element || !needsWidth) return;

    const observer = new ResizeObserver(([entry]) => {
      // A collapsed or hidden container reports 0, which is "not measured yet"
      // rather than "no room".
      const measured = entry?.contentRect.width ?? 0;
      // Under one step there is nothing honest to report: rounding up would
      // hand the layout more width than the canvas has, which is the one thing
      // the flooring below exists to prevent.
      if (measured < WIDTH_STEP_PX) return;

      setWidth(Math.floor(measured / WIDTH_STEP_PX) * WIDTH_STEP_PX);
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
          style={{ height: isMobile ? CHART_HEIGHT_MOBILE_PX : CHART_HEIGHT_PX, width: '100%' }}
        />
      ) : (
        <div className="flex items-center justify-center py-16 text-muted-foreground">
          No data points available for this run.
        </div>
      )}
    </div>
  );
}
