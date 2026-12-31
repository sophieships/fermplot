import { IconDots } from '@tabler/icons-react';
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
import type { EChartsInstance } from 'echarts-for-react';
import { useCallback, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { NotePins } from '@/components/notes/note-pins';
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
import { plotLabelWithRange } from '@/lib/chart-rules';
import { lightChartTheme, useChartTheme } from '@/lib/chart-theme';
import { pluralize } from '@/lib/count-label';
import { formatCount } from '@/lib/format-number';
import { formatUnitSymbol } from '@/lib/units';
import { showChartCursor } from './chart-cursor';
import { type ChartWindow, type DataZoomEvent, dataZoomWindow } from './chart-window';
import { EChart } from './echart';
import { PANEL_RIGHT_PX } from './event-label-placement';
import { FigureItems, type PanelContext, useGridFigure, visibleOption } from './figure-menu';
import {
  buildMetricPanelOption,
  type MetricPanelExtraSeries,
  type MetricPanelInput,
  metricPanelLogOmissions,
  nearestPlottedHours,
  panelEventMarkers,
  panelSlotColor,
  plottedHours,
  type YAxisScale,
} from './metric-panel-option';
import { PANEL_CHART_HEIGHT_PX, PANEL_TOP_PX } from './panel-style';
import { eventHoursNear } from './run-event-markers';
import { SeriesSwatch } from './series-swatch';
import { useChartZoom } from './use-chart-zoom';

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

export interface MetricPanelProps {
  inspect?: (instance: EChartsInstance) => React.ReactNode;
  chart: Omit<MetricPanelInput, 'theme'>;
  pins?: Pick<React.ComponentProps<typeof NotePins>, 'origins' | 'runClock'>;
  extraSeries?: MetricPanelExtraSeries;
  /** Apart from `chart`, so a change in one panel's ticks keeps the other panels' chart objects. */
  gutterPx?: number;
  groupId: string;
  footnote: React.ReactNode;
  /** The linked group's cursor time, drawn on this panel whichever panel the pointer is over. */
  cursorHours: number | null;
  cursorStops?: readonly number[];
  onInspect?: (anchor: { x: number; y: number; keyboard?: boolean }) => void;
  onCursorChange?: (hours: number | null) => void;
  visibleWindow?: ChartWindow | null;
  onZoomChange?: (window: ChartWindow | null) => void;
  figure?: PanelContext;
  figureIndex?: number;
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

/** One metric on one axis, in one card (#568). */
export function MetricPanel({
  chart,
  extraSeries,
  pins,
  gutterPx,
  groupId,
  footnote,
  cursorHours,
  cursorStops,
  onCursorChange,
  onInspect,
  inspect,
  onZoomChange,
  visibleWindow,
  figure,
  figureIndex = 0,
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
  const controlsId = useId();
  const logReasonId = useId();
  const unit = formatUnitSymbol(chart.unit);
  // Memoised: `echarts-for-react` deep-compares `option` and a differing one costs the
  // zoom, and a rebuilt option never compares equal because its formatters are functions.
  const option = useMemo(
    () => buildMetricPanelOption({ ...chart, gutterPx, theme }, extraSeries),
    [extraSeries, chart, gutterPx, theme]
  );

  const [instance, setInstance] = useState<EChartsInstance | null>(null);
  const log = chart.yScale === 'log';
  const omissions = useMemo(() => (log ? metricPanelLogOmissions(chart) : null), [chart, log]);
  const logNote = omissions?.omitted
    ? `${formatCount(omissions.omitted)} nonpositive ${pluralize(omissions.omitted, 'point')} not drawn on the log axis`
    : '';
  const readFigure = () => ({
    name: [figure?.name, chart.metricName].filter(Boolean).join('-'),
    panels: [
      {
        title: [chart.metricName, unit, chart.yScale === 'log' ? 'log scale' : null]
          .filter(Boolean)
          .join(' · '),
        notes: [
          ...(figure?.notes ?? []),
          logNote,
          typeof footnote === 'string' ? footnote : '',
        ].filter(Boolean),
        option: visibleOption(
          buildMetricPanelOption({ ...chart, gutterPx, theme: lightChartTheme() }, extraSeries),
          instance
        ),
        provenance: figure?.provenance,
      },
    ],
  });
  useGridFigure(figureIndex, readFigure);
  const fade = useCallback(
    (target: EChartsInstance) => {
      if (!dimmedSeriesKeys) return;
      const faded = buildMetricPanelOption(
        {
          ...chart,
          series: chart.series?.map((entry) => ({
            ...entry,
            dimmed: dimmedSeriesKeys.has(entry.key),
          })),
          theme,
        },
        extraSeries
      );
      target.setOption({ series: faded.series }, { notMerge: false });
    },
    [extraSeries, dimmedSeriesKeys, chart, theme]
  );
  const fadeRef = useRef(fade);
  fadeRef.current = fade;
  // A layout effect runs after the chart component has applied a rebuilt option in the same
  // commit, so the fade is back before the frame is painted.
  useLayoutEffect(() => {
    if (instance) fade(instance);
  }, [option, fade, instance]);

  useChartZoom(instance, option, chart.xDomain, visibleWindow);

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
      const { left } = option.grid;
      const visible = [hoursAt(left), hoursAt(box.width - PANEL_RIGHT_PX)] as const;
      const onEvent = eventHoursNear(
        panelEventMarkers(chart),
        point[0],
        (hours) => Number(instance.convertToPixel({ xAxisIndex: 0 }, hours)),
        (px) => px >= left && px <= box.width - PANEL_RIGHT_PX
      );
      cursorRef.current?.(
        instance.containPixel({ gridIndex: 0 }, point)
          ? (onEvent ?? nearestPlottedHours(chart, hoursAt(point[0]), visible, cursorStops))
          : null
      );
    },
    [chart, option, instance, cursorStops]
  );

  const tap = useRef<{ x: number; y: number } | null>(null);
  function readTap(event: React.PointerEvent<HTMLDivElement>) {
    const start = tap.current;
    tap.current = null;
    if (!start || !onInspect || event.pointerType !== 'touch') return;
    if (Math.hypot(start.x - event.clientX, start.y - event.clientY) > 8) return;
    event.currentTarget.focus({ preventScroll: true });
    onInspect({ x: event.clientX, y: event.clientY });
    trackCursor(event);
  }

  const plotRef = useRef<HTMLDivElement>(null);
  const inspecting = cursorHours !== null && !!onInspect;
  useLayoutEffect(() => {
    const plot = plotRef.current;
    if (!inspecting || !plot) return;
    // Focus can scroll the plot into view before Home, then deliver the scroll event afterward.
    const anchor = plot.getBoundingClientRect();
    const clear = () => {
      const box = plot.getBoundingClientRect();
      if (box.left !== anchor.left || box.top !== anchor.top) cursorRef.current?.(null);
    };
    window.addEventListener('scroll', clear, true);
    return () => window.removeEventListener('scroll', clear, true);
  }, [inspecting]);

  function readKey(event: React.KeyboardEvent<HTMLDivElement>) {
    if (!instance || !onInspect || event.altKey || event.ctrlKey || event.metaKey) return;
    const { key, currentTarget } = event;
    if (key === 'Escape') {
      cursorRef.current?.(null);
      return;
    }
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End', 'Enter', '+', '=', '-'].includes(key)) return;
    event.preventDefault();
    const box = currentTarget.getBoundingClientRect();
    const at = (x: number) => Number(instance.convertFromPixel({ xAxisIndex: 0 }, x));
    const [start, end] = visibleWindow ?? [at(option.grid.left), at(box.width - PANEL_RIGHT_PX)];
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return;
    const pan = event.shiftKey && (key === 'ArrowLeft' || key === 'ArrowRight');
    if (pan || key === '+' || key === '=' || key === '-') {
      const width = pan ? end - start : (end - start) * (key === '-' ? 2 : 0.5);
      if (key === '-' && width / 2 >= chart.xDomain[1] - chart.xDomain[0]) {
        zoomRef.current?.(null);
        return;
      }
      const center = pan
        ? (start + end) / 2 + (key === 'ArrowLeft' ? -width : width) / 4
        : (cursorHours ?? (start + end) / 2);
      const left = Math.max(
        chart.xDomain[0],
        Math.min(center - width / 2, chart.xDomain[1] - width)
      );
      instance.dispatchAction({
        type: 'dataZoom',
        startValue: left,
        endValue: Math.min(left + width, chart.xDomain[1]),
      });
      return;
    }
    const times = plottedHours(chart, [start, end], cursorStops).sort((a, b) => a - b);
    const previous = key === 'ArrowLeft';
    const first = times[0];
    const last = times.at(-1);
    const next =
      key === 'Home'
        ? first
        : key === 'End'
          ? last
          : key === 'Enter'
            ? (cursorHours ?? first)
            : previous
              ? (times.findLast((t) => cursorHours === null || t < cursorHours) ?? first)
              : (times.find((t) => cursorHours === null || t > cursorHours) ?? last);
    if (next === undefined) return;
    onInspect({
      x: box.left + Number(instance.convertToPixel({ xAxisIndex: 0 }, next)),
      y: box.top + box.height / 2,
      keyboard: true,
    });
    cursorRef.current?.(next);
  }

  // After the chart component applies a rebuilt option, which drops the pointer, and before
  // the frame is painted.
  useLayoutEffect(() => {
    if (!instance || instance.isDisposed()) return;
    showChartCursor(instance, cursorHours, PANEL_CHART_HEIGHT_PX / 2);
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
          <SeriesSwatch shape="line" color={panelSlotColor(chart.slot ?? 0, theme)} />
        )}
        <span id={headingId} className="truncate text-sm font-medium" title={titleDetail}>
          {chart.metricName}
        </span>
        {unit && <span className="shrink-0 font-mono text-xs text-muted-foreground">· {unit}</span>}
        {titleMeta}
        {log && (
          <span
            // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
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
            <FigureItems read={readFigure} />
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
        {onInspect && (
          <span id={controlsId} className="sr-only">
            Left and right arrows read points. Plus and minus zoom. Shift with left or right arrow
            pans. Escape hides the reading.
          </span>
        )}
        <div
          className="mt-1 focus-visible:ring-2 focus-visible:ring-ring"
          ref={plotRef}
          role="img"
          tabIndex={onInspect ? 0 : undefined}
          aria-describedby={onInspect ? controlsId : undefined}
          onKeyDown={readKey}
          onBlur={() => cursorRef.current?.(null)}
          aria-label={plotLabelWithRange(
            plotLabel ?? `${chart.metricName} against elapsed hours`,
            option.yAxis
          )}
          style={{ height: PANEL_CHART_HEIGHT_PX }}
          // Capture: ECharts' pan handler stops the move event at the canvas while dragging.
          onPointerMoveCapture={trackCursor}
          onPointerDownCapture={(event) => {
            tap.current =
              event.isPrimary && event.pointerType === 'touch'
                ? { x: event.clientX, y: event.clientY }
                : null;
          }}
          onPointerUpCapture={readTap}
          onPointerLeave={(event) => {
            if (event.pointerType !== 'touch') cursorRef.current?.(null);
          }}
        >
          <EChart
            echarts={echarts}
            option={option}
            notMerge={true}
            onChartReady={onChartReady}
            onEvents={events}
            style={{ height: '100%', width: '100%' }}
          />
        </div>
        {pins && <NotePins instance={instance} {...pins} top={PANEL_TOP_PX + 6} />}
        {/* Over the plot, not instead of it: disposing the instance to show this would cost
            the panel its zoom and its place in the linked group. */}
        {omissions?.drawn === 0 && (
          <p className="pointer-events-none absolute inset-0 flex items-center justify-center px-3 text-center text-xs text-muted-foreground">
            No positive values to draw on a log axis. Choose Linear from the panel menu.
          </p>
        )}
      </div>
      {logNote && <p className="mt-1.5 text-xs text-muted-foreground">{logNote}</p>}
      <div className="mt-1 flex flex-wrap items-center justify-between gap-x-2 text-xs text-muted-foreground">
        {footnote && <p>{footnote}</p>}
        {instance && inspect?.(instance)}
      </div>
    </section>
  );
}
