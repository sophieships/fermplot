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
import type { CohortPanel } from '@/features/comparison/lib/compare-cohort';
import {
  buildCompareOverlayOption,
  OVERLAY_CHART_HEIGHT_PX,
  overlayAxisGroup,
} from '@/features/comparison/lib/compare-overlay-option';
import { MetricHoverCard, type MetricHoverRow } from '@/features/runs/components/metric-hover-card';
import { useChartTheme } from '@/lib/chart-theme';
import { formatUnitSymbol } from '@/lib/units';
import { nearestTemporalObservation } from '@/lib/temporal-nearest';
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
const HOVER_CARD_WIDTH_PX = 304;
const HOVER_CARD_MARGIN_PX = 8;
const HOVER_CARD_OFFSET_PX = 12;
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
}

export function CompareOverlay({
  panels,
  cohortRunCount,
  xDomain,
  xMode,
  clockOriginMs,
  eventBands,
  slotColor,
}: CompareOverlayProps) {
  const theme = useChartTheme();
  const containerRef = useRef<HTMLDivElement>(null);
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<{ left: number; top: number } | null>(null);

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
    const left = Math.min(
      Math.max(event.clientX - box.left + HOVER_CARD_OFFSET_PX, HOVER_CARD_MARGIN_PX),
      Math.max(box.width - HOVER_CARD_WIDTH_PX - HOVER_CARD_MARGIN_PX, HOVER_CARD_MARGIN_PX)
    );
    setPointer({ left, top: event.clientY - box.top + HOVER_CARD_OFFSET_PX });
  }, []);

  const plotted = axes.flat();
  const runCount = new Set(plotted.flatMap((panel) => panel.series.map((entry) => entry.runId)))
    .size;
  const rows: MetricHoverRow[] =
    cursorHours === null
      ? []
      : plotted.flatMap((panel) =>
          panel.series.map((entry): MetricHoverRow => {
            const match = nearestTemporalObservation(
              entry.samples,
              cursorHours,
              entry.toleranceHours,
              (sample) => sample.hours
            );
            const sample = match.observation;
            return {
              code: entry.seriesId,
              name: `${entry.seriesName} · ${panel.name}`,
              unit: panel.unit,
              value: match.withinTolerance ? (sample?.value ?? null) : null,
              observationHours: match.observationHours,
              nearby: match.withinTolerance,
              slot: entry.slot,
              quality: match.withinTolerance ? sample?.quality : undefined,
            };
          })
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
          <span key={AXIS_SIDES[index]} className="flex items-center gap-1.5 text-xs">
            <svg width="14" height="4" aria-hidden="true">
              <line
                x1="0"
                y1="2"
                x2="14"
                y2="2"
                stroke="currentColor"
                strokeWidth="1.5"
                className="text-muted-foreground"
                strokeDasharray={index > 0 ? '3 2.5' : undefined}
              />
            </svg>
            {group.map((panel) => panel.name).join(', ')}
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
