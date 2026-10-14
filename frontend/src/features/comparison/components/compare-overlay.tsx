'use client';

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
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { type CohortPanel, cohortHoverRows } from '@/features/comparison/lib/compare-cohort';
import {
  buildCompareOverlayOption,
  OVERLAY_CHART_HEIGHT_PX,
  overlayAxisGroup,
  overlayMetricDash,
} from '@/features/comparison/lib/compare-overlay-option';
import {
  type HoverCardPosition,
  hoverCardPosition,
  MetricHoverCard,
  type MetricHoverRow,
} from '@/features/runs/components/metric-hover-card';
import { useChartTheme } from '@/lib/chart-theme';
import { formatUnitSymbol } from '@/lib/units';
import { countLabel, pluralize } from '@/lib/count-label';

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

interface UpdateAxisPointerEvent {
  axesInfo?: { axisDim: string; value: number }[];
}

const AXIS_SIDES = ['left', 'right'] as const;
// The design's content width, until the chart has been measured.
const OVERLAY_FALLBACK_WIDTH_PX = 900;

interface CompareOverlayProps {
  panels: readonly CohortPanel[];
  cohortRunCount: number;
  xDomain: [number, number];
  xMode: 'relative' | 'clock';
  clockOriginMs: number | null;
  eventBands: readonly MetricPanelEventBand[];
  slotColor: (slot: number) => string;
  highlightRunId: string | null;
}

export function CompareOverlay({
  panels,
  cohortRunCount,
  xDomain,
  xMode,
  clockOriginMs,
  eventBands,
  slotColor,
  highlightRunId,
}: CompareOverlayProps) {
  const theme = useChartTheme();
  const containerRef = useRef<HTMLDivElement>(null);
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<HoverCardPosition | null>(null);

  const plotRef = useRef<HTMLDivElement>(null);
  const [plotWidthPx, setPlotWidthPx] = useState(OVERLAY_FALLBACK_WIDTH_PX);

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

  const { axes, leftBehind } = useMemo(() => overlayAxisGroup(panels), [panels]);
  const option = useMemo(
    () =>
      buildCompareOverlayOption({
        panels,
        xDomain,
        xMode,
        clockOriginMs,
        eventBands,
        theme,
        plotWidthPx,
      }),
    [panels, xDomain, xMode, clockOriginMs, eventBands, theme, plotWidthPx]
  );

  // The highlight merges into the live chart instead of rebuilding `option`, which would
  // reset the zoom. A layout effect, so a rebuilt option is faded again before it is painted.
  const chartRef = useRef<ReactEChartsCore>(null);
  useLayoutEffect(() => {
    const instance = chartRef.current?.getEchartsInstance();
    if (!instance) return;
    const faded = buildCompareOverlayOption({
      panels,
      xDomain,
      xMode,
      clockOriginMs,
      eventBands,
      theme,
      plotWidthPx,
      highlightRunId,
    });
    instance.setOption({ series: faded.series }, { notMerge: false });
  }, [option, panels, xDomain, xMode, clockOriginMs, eventBands, theme, plotWidthPx, highlightRunId]);

  const cursorRef = useRef(setCursorHours);
  cursorRef.current = setCursorHours;
  const events = useMemo(
    () => ({
      updateAxisPointer: (event: UpdateAxisPointerEvent) => {
        const x = event.axesInfo?.find((axis) => axis.axisDim === 'x');
        cursorRef.current(x ? Number(x.value) : null);
      },
      globalout: () => cursorRef.current(null),
    }),
    []
  );

  const onChartReady = useCallback((instance: ECharts) => instance.resize(), []);

  const trackPointer = useCallback((event: React.MouseEvent<HTMLDivElement>) => {
    const box = containerRef.current?.getBoundingClientRect();
    if (!box) return;
    setPointer(hoverCardPosition(event, box));
  }, []);

  const plotted = axes.flat();
  const runCount = new Set(plotted.flatMap((panel) => panel.series.map((entry) => entry.runId)))
    .size;
  const rows: MetricHoverRow[] =
    cursorHours === null
      ? []
      : plotted.flatMap((panel) =>
          cohortHoverRows(panel, cursorHours, (entry) => `${entry.seriesName} · ${panel.name}`)
        );

  return (
    <section
      className="relative rounded-lg border bg-card px-3 py-2.5"
      aria-label="Overlay — one axis group"
      data-testid="compare-overlay"
      onMouseMove={trackPointer}
      onMouseLeave={() => {
        setCursorHours(null);
        setPointer(null);
      }}
      ref={containerRef}
    >
      <header className="flex flex-wrap items-center gap-x-3.5 gap-y-1">
        <span className="text-sm font-medium">Overlay</span>
        <span className="text-xs text-muted-foreground">
          ·{' '}
          {runCount !== cohortRunCount && (
            <>
              <span className="font-mono tabular-nums">{runCount}</span> of{' '}
              <span className="font-mono tabular-nums">{cohortRunCount}</span>{' '}
              {pluralize(cohortRunCount, 'run')} ·{' '}
            </>
          )}
          <span className="font-mono tabular-nums">{plotted.length}</span> metrics
        </span>
        <span className="flex-1" />
        {axes.map((group, index) => (
          <span key={AXIS_SIDES[index]} className="flex items-center gap-2 text-xs">
            {group.map((panel) => (
              <span key={panel.code} className="flex items-center gap-1.5" data-testid="overlay-metric-key">
                <MetricLineSample dash={overlayMetricDash(plotted.indexOf(panel))} />
                {panel.name}
              </span>
            ))}
            {formatUnitSymbol(group[0]?.unit ?? null) && (
              <span className="font-mono text-muted-foreground">
                {formatUnitSymbol(group[0].unit)}
              </span>
            )}
            <span className="text-muted-foreground">{AXIS_SIDES[index]}</span>
          </span>
        ))}
      </header>
      <div
        ref={plotRef}
        className="mt-1"
        role="img"
        aria-label={`${plotted.length} metrics for ${countLabel(runCount, 'run')} on one axis group`}
        style={{ height: OVERLAY_CHART_HEIGHT_PX }}
      >
        <ReactEChartsCore
          ref={chartRef}
          echarts={echarts}
          option={option}
          notMerge={true}
          onChartReady={onChartReady}
          onEvents={events}
          style={{ height: '100%', width: '100%' }}
        />
      </div>
      {leftBehind.length > 0 && (
        <p className="mt-1.5 text-xs text-muted-foreground">
          {leftBehind.map((panel) => panel.name).join(', ')}{' '}
          {pluralize(leftBehind.length, 'stays', 'stay')} in Grid view.
        </p>
      )}
      {cursorHours !== null && pointer && rows.length > 0 && (
        <MetricHoverCard
          hours={cursorHours}
          clockOriginMs={clockOriginMs}
          xMode={xMode}
          rows={rows}
          slotColor={slotColor}
          position={pointer}
        />
      )}
    </section>
  );
}

/** The legend's line sample, in the dash the chart draws that metric with. */
function MetricLineSample({ dash }: { dash: readonly number[] | null }) {
  return (
    <svg width="14" height="4" aria-hidden="true">
      <line
        x1="0"
        y1="2"
        x2="14"
        y2="2"
        stroke="currentColor"
        strokeWidth="1.5"
        className="text-muted-foreground"
        strokeDasharray={dash?.join(' ')}
      />
    </svg>
  );
}
