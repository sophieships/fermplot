import { CustomChart, LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  ToolboxComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import type { EChartsInstance } from 'echarts-for-react';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { FigureButton, visibleOption } from '@/components/charts/figure-menu';
import { NotePins } from '@/components/notes/note-pins';
import type {
  KindedRunEventSummary,
  RunAssayResult,
  RunDataResponse,
} from '@/lib/api/endpoints/runs';
import type { SampleRead } from '@/lib/api/endpoints/samples';
import { lightChartTheme, useChartTheme } from '@/lib/chart-theme';
import type { AxisId, PlotLayout } from '@/lib/validation/plot-layout.schema';
import {
  type ChartWindow,
  type DataZoomEvent,
  dataZoomWindow,
  keyboardWindow,
} from './chart-window';
import { EChart } from './echart';
import type { YAxisScale } from './metric-panel-option';
import { RUN_CHART_HEIGHT_CLASS } from './run-chart-height';
import { drawnAxes } from './run-time-series-layout';
import { buildRunTimeSeriesOption } from './run-time-series-option';
import { hasRunTimeSeriesPoints, type RunAssayOverlay } from './run-time-series-options';
import { useChartZoom } from './use-chart-zoom';

echarts.use([
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  MarkAreaComponent,
  MarkLineComponent,
  CustomChart,
  LineChart,
  ScatterChart,
  CanvasRenderer,
]);

// Width granularity: every width change rebuilds the option, which resets the zoom, so
// an un-stepped observer would reset it on every frame of a window drag.
const WIDTH_STEP_PX = 50;

interface RunTimeSeriesChartProps {
  inspect?: (instance: EChartsInstance) => React.ReactNode;
  notes?: readonly string[];
  figureTitle?: string;
  data: RunDataResponse;
  layout: PlotLayout;
  assayResults?: RunAssayResult[];
  samples?: SampleRead[];
  runClock?: boolean;
  events?: readonly KindedRunEventSummary[];
  onZoomChange?: (window: ChartWindow | null) => void;
  /** Keyed by the layout axis `id`; an axis this omits is linear (#803). */
  axisScales?: ReadonlyMap<AxisId, YAxisScale>;
  /** Defaults to true. */
  showLegend?: boolean;
  /** Fixed x bounds; omitted, the axis fits the data. */
  xDomain?: ChartWindow;
  visibleWindow?: ChartWindow | null;
  /** Colour slot by series id or assay group key; omitted, series are coloured in plot order. */
  seriesSlots?: ReadonlyMap<string, number>;
}

export function RunTimeSeriesChart({
  notes = [],
  figureTitle,
  data,
  layout,
  assayResults,
  samples,
  runClock,
  events,
  inspect,
  onZoomChange,
  axisScales,
  showLegend,
  xDomain,
  visibleWindow,
  seriesSlots,
}: RunTimeSeriesChartProps) {
  const theme = useChartTheme();
  const controlsId = useId();
  const [instance, setInstance] = useState<EChartsInstance | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState<number | null>(null);
  const zoomRef = useRef(onZoomChange);
  zoomRef.current = onZoomChange;
  const domain: ChartWindow = xDomain ?? [
    data.unified_time[0] ?? 0,
    data.unified_time[data.unified_time.length - 1] ?? 0,
  ];
  const domainRef = useRef(domain);
  domainRef.current = domain;
  const eventsRef = useRef({
    datazoom: (event: DataZoomEvent) => zoomRef.current?.(dataZoomWindow(event, domainRef.current)),
    restore: () => zoomRef.current?.(null),
  });

  // A single axis is never measured: a rebuilt option resets the zoom, and its margins do not
  // depend on the width. Counted as drawn, since `hidden` can leave one axis.
  const needsWidth = drawnAxes(layout).length > 1;

  useEffect(() => {
    const element = containerRef.current;
    if (!element || !needsWidth) return;

    const observer = new ResizeObserver(([entry]) => {
      const measured = entry?.contentRect.width ?? 0;
      // Rounding up would give the layout more width than the canvas has.
      if (measured < WIDTH_STEP_PX) return;

      setWidth(Math.floor(measured / WIDTH_STEP_PX) * WIDTH_STEP_PX);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [needsWidth]);

  const overlay = useMemo<RunAssayOverlay | undefined>(
    () =>
      assayResults && assayResults.length > 0
        ? { results: assayResults, samples: samples ?? [] }
        : undefined,
    [assayResults, samples]
  );

  const build = useCallback(
    (theme: ReturnType<typeof lightChartTheme>) =>
      buildRunTimeSeriesOption(data, layout, {
        theme,
        width,
        overlay,
        events,
        axisScales,
        showLegend,
        xDomain,
        seriesSlots,
      }),
    [data, layout, width, overlay, events, axisScales, showLegend, xDomain, seriesSlots]
  );
  const option = useMemo(
    () => (hasRunTimeSeriesPoints(data, overlay) ? build(theme) : null),
    [data, overlay, build, theme]
  );
  useChartZoom(instance, option, domain, visibleWindow);

  function navigate(event: React.KeyboardEvent<HTMLDivElement>) {
    if (!instance || !onZoomChange || event.altKey || event.ctrlKey || event.metaKey) return;
    const next = keyboardWindow(event, domain, visibleWindow ?? domain);
    if (!next) return;
    event.preventDefault();
    instance.dispatchAction({ type: 'dataZoom', startValue: next[0], endValue: next[1] });
  }

  return (
    <div ref={containerRef}>
      {option && (
        <FigureButton
          read={() => ({
            name: figureTitle ?? `run-${data.run_id}-overlay`,
            panels: [
              {
                title: figureTitle ?? 'Run overlay',
                notes,
                option: visibleOption(build(lightChartTheme()), instance),
              },
            ],
          })}
        />
      )}
      {option ? (
        // On a wrapper: `echarts-for-react` spreads its own `{ height: 300 }` inline style
        // (`lib/core.js`), which beats a class on the chart element.
        <div className={`relative ${RUN_CHART_HEIGHT_CLASS}`}>
          {onZoomChange && (
            <span id={controlsId} className="sr-only">
              Plus and minus zoom. Shift with left or right arrow pans.
            </span>
          )}
          <div
            role="img"
            aria-label="Run overlay against elapsed hours"
            aria-describedby={onZoomChange ? controlsId : undefined}
            tabIndex={onZoomChange ? 0 : undefined}
            onKeyDown={navigate}
            className="size-full"
          >
            <EChart
              echarts={echarts}
              onChartReady={setInstance}
              option={option}
              notMerge={true}
              onEvents={eventsRef.current}
              style={{ height: '100%', width: '100%' }}
            />
          </div>
          <NotePins
            instance={instance}
            runClock={runClock}
            origins={data.variables.flatMap((v) => v.observation_origins)}
            top={Number(!Array.isArray(option.grid) && option.grid?.top) + 6}
          />
        </div>
      ) : (
        <div className="flex items-center justify-center py-16 text-muted-foreground">
          No data points available for this run.
        </div>
      )}
      {option && instance && inspect?.(instance)}
    </div>
  );
}
