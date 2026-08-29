'use client';

import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  ToolboxComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useEffect, useRef, useState } from 'react';
import { useChartTheme } from '@/lib/chart-theme';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { type ChartWindow, type DataZoomEvent, dataZoomWindow } from './chart-window';
import { RUN_CHART_HEIGHT_CLASS } from './run-chart-height';
import { drawnAxes } from './run-time-series-layout';
import { buildRunTimeSeriesOption } from './run-time-series-option';
import { hasRunTimeSeriesPoints, type RunAssayOverlay } from './run-time-series-options';

echarts.use([
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  MarkLineComponent,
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

interface RunTimeSeriesChartProps {
  data: RunDataResponse;
  /** Which variables go on which axis; owned by the caller so it can be remembered. */
  layout: PlotLayout;
  assayResults?: AssayResultRead[];
  samples?: SampleRead[];
  /** The run's events, drawn as markers on the time axis. */
  events?: readonly RunEventSummary[];
  /** The run's wall-clock start; without it an event cannot be placed on elapsed time. */
  runStartTsUtc?: string | null;
  onZoomChange?: (window: ChartWindow | null) => void;
}

export function RunTimeSeriesChart({
  data,
  layout,
  assayResults,
  samples,
  events,
  runStartTsUtc,
  onZoomChange,
}: RunTimeSeriesChartProps) {
  const theme = useChartTheme();
  const containerRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState<number | null>(null);
  const zoomRef = useRef(onZoomChange);
  zoomRef.current = onZoomChange;
  const domain: ChartWindow = [
    data.unified_time[0] ?? 0,
    data.unified_time[data.unified_time.length - 1] ?? 0,
  ];
  const domainRef = useRef(domain);
  domainRef.current = domain;
  const eventsRef = useRef({
    datazoom: (event: DataZoomEvent) => zoomRef.current?.(dataZoomWindow(event, domainRef.current)),
  });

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
        theme,
        width,
        overlay,
        events,
        runStartTsUtc,
      })
    : null;

  return (
    <div ref={containerRef}>
      {option ? (
        // The height is the wrapper's, not the chart's: `echarts-for-react`
        // always spreads its own `{ height: 300 }` into the inline style
        // (`lib/core.js:161`), and an inline height beats a class, so a class on
        // the chart element itself would be dead.
        <div className={RUN_CHART_HEIGHT_CLASS}>
          <ReactEChartsCore
            echarts={echarts}
            option={option}
            notMerge={true}
            onEvents={eventsRef.current}
            style={{ height: '100%', width: '100%' }}
          />
        </div>
      ) : (
        <div className="flex items-center justify-center py-16 text-muted-foreground">
          No data points available for this run.
        </div>
      )}
    </div>
  );
}
