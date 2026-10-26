'use client';

import { IconDots } from '@tabler/icons-react';
import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components';
import type { ECharts } from 'echarts/core';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import type { EChartsInstance } from 'echarts-for-react';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useCallback, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useChartTheme } from '@/lib/chart-theme';
import { formatCount } from '@/lib/format-number';
import { formatUnitSymbol } from '@/lib/units';
import { pluralize } from '@/lib/count-label';
import { type ChartWindow, type DataZoomEvent, dataZoomWindow } from './chart-window';
import { PANEL_RIGHT_PX, PANEL_Y_GUTTER_PX } from './event-label-placement';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  metricPanelLogOmissions,
  nearestPlottedHours,
  PANEL_CHART_HEIGHT_PX,
  PANEL_WIDTH,
  panelSlotColor,
  type YAxisScale,
} from './metric-panel-option';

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

export interface MetricPanelProps {
  chart: Omit<MetricPanelInput, 'theme' | 'plotWidthPx'>;
  groupId: string;
  footnote: React.ReactNode;
  /** The linked group's cursor time, drawn on this panel whichever panel the pointer is over. */
  cursorHours: number | null;
  onCursorChange?: (hours: number | null) => void;
  onZoomChange?: (window: ChartWindow | null) => void;
  onExportPng?: () => void;
  onViewAsTable?: () => void;
  onExportCsv?: () => void;
  /** Given, the panel menu offers the y axis scale; omitted, there is no such control. */
  onYScaleChange?: (scale: YAxisScale) => void;
  /** Given, the Log scale is offered but disabled, and the menu states this reason. */
  logUnavailableReason?: string | null;
  exportCsvLabel?: string;
  showSlotSwatch?: boolean;
  titleMeta?: React.ReactNode;
  titleDetail?: string;
  plotLabel?: string;
  /**
   * Series faded behind a highlighted run. Applied as a merge into the live chart, so a
   * change keeps the panel's zoom; given at all, the panel keeps it applied.
   */
  dimmedSeriesKeys?: ReadonlySet<string>;
}

interface SavedZoom {
  start: number;
  end: number;
  xDomain: readonly [number, number];
}

type CursorTarget = Pick<ECharts, 'convertToPixel' | 'dispatchAction'>;

/** Draws the panel's cursor at `hours`, or hides it. */
export function showPanelCursor(instance: CursorTarget, hours: number | null): void {
  if (hours === null) {
    instance.dispatchAction({ type: 'updateAxisPointer', currTrigger: 'leave' }, { silent: true });
    return;
  }
  // `x` and `y` must name a point inside the grid or ECharts hides the pointer; the value
  // itself comes from `axesInfo`. Silent, so the linked group does not re-dispatch it.
  instance.dispatchAction(
    {
      type: 'updateAxisPointer',
      x: instance.convertToPixel({ xAxisIndex: 0 }, hours),
      y: PANEL_CHART_HEIGHT_PX / 2,
      axesInfo: [{ axisDim: 'x', axisIndex: 0, value: hours }],
    },
    { silent: true }
  );
}

/** One metric on one axis, in one card (#568). */
export function MetricPanel({
  chart,
  groupId,
  footnote,
  cursorHours,
  onCursorChange,
  onZoomChange,
  onExportPng,
  onViewAsTable,
  onExportCsv,
  onYScaleChange,
  logUnavailableReason = null,
  exportCsvLabel = 'Export CSV',
  showSlotSwatch = true,
  titleMeta,
  titleDetail,
  plotLabel,
  dimmedSeriesKeys,
}: MetricPanelProps) {
  const theme = useChartTheme();
  const headingId = useId();
  const logReasonId = useId();
  const unit = formatUnitSymbol(chart.unit);
  const plotRef = useRef<HTMLDivElement>(null);
  const [plotWidthPx, setPlotWidthPx] = useState(PANEL_WIDTH);

  useLayoutEffect(() => {
    const element = plotRef.current;
    if (!element) return;
    const measure = (width: number) => {
      if (width > 0) setPlotWidthPx(width);
    };
    measure(element.clientWidth);
    const observer = new ResizeObserver(([entry]) => {
      if (entry) measure(entry.contentRect.width);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Memoised: `echarts-for-react` deep-compares `option` and a differing one costs the
  // zoom, and a rebuilt option never compares equal because its formatters are functions.
  const option = useMemo(
    () => buildMetricPanelOption({ ...chart, theme, plotWidthPx }),
    [chart, plotWidthPx, theme]
  );

  const [instance, setInstance] = useState<EChartsInstance | null>(null);
  const fade = useCallback(
    (target: EChartsInstance) => {
      if (!dimmedSeriesKeys) return;
      const faded = buildMetricPanelOption({
        ...chart,
        series: chart.series?.map((entry) => ({
          ...entry,
          dimmed: dimmedSeriesKeys.has(entry.key),
        })),
        theme,
        plotWidthPx,
      });
      target.setOption({ series: faded.series }, { notMerge: false });
    },
    [dimmedSeriesKeys, chart, theme, plotWidthPx]
  );
  const fadeRef = useRef(fade);
  fadeRef.current = fade;
  // A layout effect runs after the chart component has applied a rebuilt option in the same
  // commit, so the fade is back before the frame is painted.
  useLayoutEffect(() => {
    if (instance) fade(instance);
  }, [option, fade, instance]);

  // A rebuilt option replaces the chart whole (`notMerge`), which resets its zoom. The window is
  // read in the cleanup, before the replacement is applied, and put back after it, so a scale
  // or width change keeps the time window the linked panels still show. A new x domain resets it.
  const savedZoomRef = useRef<SavedZoom | null>(null);
  useLayoutEffect(() => {
    if (!instance) return;
    const saved = savedZoomRef.current;
    if (
      saved &&
      saved.xDomain[0] === chart.xDomain[0] &&
      saved.xDomain[1] === chart.xDomain[1] &&
      (saved.start > 0 || saved.end < 100)
    ) {
      instance.dispatchAction({ type: 'dataZoom', start: saved.start, end: saved.end });
    }
    return () => {
      if (instance.isDisposed()) return;
      const zoom = (instance.getOption()?.dataZoom as { start?: number; end?: number }[] | undefined)?.[0];
      savedZoomRef.current = zoom
        ? { start: zoom.start ?? 0, end: zoom.end ?? 100, xDomain: chart.xDomain }
        : null;
    };
  }, [option, chart.xDomain, instance]);

  const log = chart.yScale === 'log';
  const omissions = useMemo(() => (log ? metricPanelLogOmissions(chart) : null), [chart, log]);

  // Fades here as well as in the effect: the wrapper paints the chart it keeps before the
  // re-render `setInstance` schedules.
  const onChartReady = useCallback(
    (ready: EChartsInstance) => {
      ready.group = groupId;
      echarts.connect(groupId);
      fadeRef.current(ready);
      setInstance(ready);
    },
    [groupId]
  );

  // Refs, so `events` below keeps one identity: `echarts-for-react` disposes and
  // re-creates the instance when `onEvents` is not deep-equal (`lib/core.js:39-45`).
  const cursorRef = useRef(onCursorChange);
  cursorRef.current = onCursorChange;
  const zoomRef = useRef(onZoomChange);
  zoomRef.current = onZoomChange;
  const domainRef = useRef(chart.xDomain);
  domainRef.current = chart.xDomain;
  const events = useMemo(
    () => ({
      // The pointer's time changed under it; the next pointer move sets a new one.
      datazoom: (event: DataZoomEvent) => {
        cursorRef.current?.(null);
        zoomRef.current?.(dataZoomWindow(event, domainRef.current));
      },
    }),
    []
  );

  const trackCursor = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (!instance) return;
      const box = event.currentTarget.getBoundingClientRect();
      const point = [event.clientX - box.left, event.clientY - box.top];
      const hoursAt = (x: number) => Number(instance.convertFromPixel({ xAxisIndex: 0 }, x));
      const visible = [hoursAt(PANEL_Y_GUTTER_PX), hoursAt(box.width - PANEL_RIGHT_PX)] as const;
      cursorRef.current?.(
        instance.containPixel({ gridIndex: 0 }, point)
          ? nearestPlottedHours(chart, hoursAt(point[0]), visible)
          : null
      );
    },
    [chart, instance]
  );

  // After the chart component applies a rebuilt option, which drops the pointer, and before
  // the frame is painted.
  useLayoutEffect(() => {
    if (!instance || instance.isDisposed()) return;
    showPanelCursor(instance, cursorHours);
  }, [cursorHours, option, instance]);

  return (
    <section
      aria-labelledby={headingId}
      className="relative rounded-lg border bg-card px-3 py-2.5"
      data-testid="metric-panel"
      data-metric={chart.metricName}
    >
      <header className="flex h-6 items-center gap-1.5">
        {showSlotSwatch && (
          <span
            aria-hidden="true"
            className="h-[3px] w-3 shrink-0 rounded-[2px]"
            style={{ backgroundColor: panelSlotColor(chart.slot ?? 0, theme) }}
          />
        )}
        <span id={headingId} className="truncate text-sm font-medium" title={titleDetail}>
          {chart.metricName}
        </span>
        {unit && <span className="shrink-0 font-mono text-xs text-muted-foreground">· {unit}</span>}
        {titleMeta}
        {log && (
          <span
            className="shrink-0 rounded-sm border px-1 font-mono text-[10px] uppercase leading-4 text-muted-foreground"
            title="Logarithmic y axis, base 10"
          >
            log
          </span>
        )}
        <span className="flex-1" />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label={`${chart.metricName} panel menu`}
              className="inline-flex size-6 shrink-0 items-center justify-center rounded-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
            >
              <IconDots className="size-4" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem disabled={!onExportPng} onSelect={() => onExportPng?.()}>
              Export PNG
            </DropdownMenuItem>
            {onExportCsv && (
              <DropdownMenuItem onSelect={() => onExportCsv()}>{exportCsvLabel}</DropdownMenuItem>
            )}
            <DropdownMenuItem disabled={!onViewAsTable} onSelect={() => onViewAsTable?.()}>
              View as table
            </DropdownMenuItem>
            {onYScaleChange && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuLabel>Y axis</DropdownMenuLabel>
                <DropdownMenuRadioGroup
                  value={chart.yScale ?? 'linear'}
                  onValueChange={(value) => {
                    if (value === 'log' && logUnavailableReason !== null) return;
                    onYScaleChange(value as YAxisScale);
                  }}
                >
                  <DropdownMenuRadioItem value="linear">Linear</DropdownMenuRadioItem>
                  <DropdownMenuRadioItem
                    value="log"
                    // aria-disabled, not disabled: the menu still focuses it, so the reason is read.
                    aria-disabled={logUnavailableReason !== null || undefined}
                    onSelect={(event) => {
                      if (logUnavailableReason !== null) event.preventDefault();
                    }}
                    className={logUnavailableReason !== null ? 'opacity-50' : undefined}
                    aria-describedby={logUnavailableReason !== null ? logReasonId : undefined}
                  >
                    Log₁₀
                  </DropdownMenuRadioItem>
                </DropdownMenuRadioGroup>
                {logUnavailableReason !== null && (
                  <p
                    id={logReasonId}
                    className="max-w-56 px-2 pb-1.5 text-xs text-muted-foreground"
                  >
                    {logUnavailableReason}
                  </p>
                )}
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </header>
      <div className="relative">
        <div
          ref={plotRef}
          className="mt-1"
          role="img"
          aria-label={plotLabel ?? `${chart.metricName} against elapsed hours`}
          style={{ height: PANEL_CHART_HEIGHT_PX }}
          // Capture: ECharts' pan handler stops the move event at the canvas while dragging.
          onPointerMoveCapture={trackCursor}
          onPointerLeave={() => cursorRef.current?.(null)}
        >
          <ReactEChartsCore
            echarts={echarts}
            option={option}
            notMerge={true}
            onChartReady={onChartReady}
            onEvents={events}
            style={{ height: '100%', width: '100%' }}
          />
        </div>
        {/* Over the plot, not instead of it: disposing the instance to show this would cost
            the panel its zoom and its place in the linked group. */}
        {omissions?.drawn === 0 && (
          <p className="pointer-events-none absolute inset-0 flex items-center justify-center px-3 text-center text-xs text-muted-foreground">
            No positive values to draw on a log axis. Choose Linear from the panel menu.
          </p>
        )}
      </div>
      {omissions !== null && omissions.omitted > 0 && (
        <p className="mt-1.5 text-xs text-muted-foreground">
          {formatCount(omissions.omitted)} nonpositive{' '}
          {pluralize(omissions.omitted, 'point')} not drawn on the log axis
        </p>
      )}
      {footnote ? <p className="mt-1.5 text-xs text-muted-foreground">{footnote}</p> : null}
    </section>
  );
}
