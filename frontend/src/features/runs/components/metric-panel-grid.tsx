'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { useCallback, useMemo, useRef, useState } from 'react';
import type { ChartWindow } from '@/components/charts/chart-window';
import { MetricPanel } from '@/components/charts/metric-panel';
import type {
  MetricPanelAssayPoint,
  MetricPanelFlaggedPoint,
  MetricPanelPhaseBand,
  RunTimeAxisMode,
  YAxisScale,
} from '@/components/charts/metric-panel-option';
import type { RunEventMarker } from '@/components/charts/run-event-markers';
import { Button } from '@/components/ui/button';
import { MetricHoverCard, type MetricHoverRow } from '@/features/runs/components/metric-hover-card';
import { MetricPanelBoundary } from '@/features/runs/components/metric-panel-boundary';
import type { ChartGapSpan } from '@/lib/chart-rules';
import { nearestTemporalObservation } from '@/lib/temporal-nearest';
import type { ObservationOrigin, SeriesDescriptor } from '@/lib/validation/series.schema';
import type { Quality } from '@/lib/validation/common.schema';
import { countLabel, pluralize } from '@/lib/count-label';

export interface MetricPanelSpec {
  descriptor: SeriesDescriptor;
  observationOrigins: ObservationOrigin[];
  code: string;
  /** The metric this panel was built for; one metric can hold several panels. */
  metricCode: string;
  name: string;
  unit: string | null;
  points: [number, number | null][];
  // The hover card reads this by the matched point's own index into `points`, so a
  // shorter or differently ordered array names another point's quality.
  qualities: Quality[];
  chartPoints: [number, number | null][];
  gapSpans: ChartGapSpan[];
  assayPoints: MetricPanelAssayPoint[];
  flaggedPoints: MetricPanelFlaggedPoint[];
  toleranceHours: number;
  footnote: string;
}

interface MetricPanelGridProps {
  panels: readonly MetricPanelSpec[];
  groupId: string;
  originLabel?: string;
  xDomain: [number, number];
  xMode: RunTimeAxisMode;
  clockOriginMs: number | null;
  events: readonly RunEventMarker[];
  productionBand: MetricPanelPhaseBand | null;
  slotColor: (slot: number) => string;
  onExportPanel: (slot: number) => void;
  onViewAsTable?: (slot: number) => void;
  onZoomChange?: (window: ChartWindow | null) => void;
  logMetrics?: ReadonlySet<string>;
  onMetricScaleChange?: (codes: readonly string[], scale: YAxisScale) => void;
}

const HOVER_CARD_WIDTH_PX = 304;
const HOVER_CARD_MARGIN_PX = 8;
const HOVER_CARD_OFFSET_PX = 12;

// Container query, not a viewport breakpoint: the sidebar is 240px at 1440 and a rail at
// 1024 (#577). The stops sit under the design's content widths (1152 / 920 / 343) because
// the box is measured before its gutters and the page padding come out of it.
export const PANEL_GRID_CLASS = 'grid gap-4 grid-cols-1 @[700px]:grid-cols-2 @[1080px]:grid-cols-3';

export function MetricPanelGrid({
  panels,
  groupId,
  originLabel,
  xDomain,
  xMode,
  clockOriginMs,
  events,
  productionBand,
  slotColor,
  onExportPanel,
  onViewAsTable,
  onZoomChange,
  logMetrics,
  onMetricScaleChange,
}: MetricPanelGridProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<{ left: number; top: number } | null>(null);
  const [failed, setFailed] = useState<ReadonlySet<string>>(new Set());
  // One token per metric code: a grid-wide token remounted all twelve panels, discarding
  // every healthy panel's zoom and cursor to retry the one that broke.
  const [retryTokens, setRetryTokens] = useState<ReadonlyMap<string, number>>(new Map());

  const markFailed = useCallback((code: string, isFailed: boolean) => {
    setFailed((current) => {
      if (current.has(code) === isFailed) return current;
      const next = new Set(current);
      if (isFailed) next.add(code);
      else next.delete(code);
      return next;
    });
  }, []);

  // Only panels still on screen: removing a chip must not leave its failure in the count.
  const failedCount = panels.filter((panel) => failed.has(panel.code)).length;

  const retryFailed = useCallback(() => {
    setRetryTokens((current) => {
      const next = new Map(current);
      for (const code of failed) next.set(code, (next.get(code) ?? 0) + 1);
      return next;
    });
  }, [failed]);

  // A fresh `chart` prop each render would rebuild every panel's ECharts option and,
  // through `onEvents`, the instance itself.
  const charts = useMemo(
    () =>
      panels.map((panel, slot) => ({
        metricName: panel.name,
        unit: panel.unit,
        points: panel.chartPoints,
        gapSpans: panel.gapSpans,
        assayPoints: panel.assayPoints,
        flaggedPoints: panel.flaggedPoints,
        events,
        productionBand,
        xDomain,
        xMode,
        clockOriginMs,
        slot,
        yScale: (logMetrics?.has(panel.metricCode) ? 'log' : 'linear') as YAxisScale,
      })),
    [panels, events, productionBand, xDomain, xMode, clockOriginMs, logMetrics]
  );

  const trackPointer = useCallback((event: React.MouseEvent<HTMLDivElement>) => {
    const box = containerRef.current?.getBoundingClientRect();
    if (!box) return;
    const left = Math.min(
      Math.max(event.clientX - box.left + HOVER_CARD_OFFSET_PX, HOVER_CARD_MARGIN_PX),
      Math.max(box.width - HOVER_CARD_WIDTH_PX - HOVER_CARD_MARGIN_PX, HOVER_CARD_MARGIN_PX)
    );
    setPointer({ left, top: event.clientY - box.top + HOVER_CARD_OFFSET_PX });
  }, []);

  const clear = useCallback(() => {
    setCursorHours(null);
    setPointer(null);
  }, []);

  const rows: MetricHoverRow[] =
    cursorHours === null
      ? []
      : panels.map((panel, slot) => {
          const match =
            panel.points.length === 0
              ? nearestTemporalObservation(
                  panel.assayPoints,
                  cursorHours,
                  panel.toleranceHours,
                  (point) => point.hours
                )
              : nearestTemporalObservation(
                  panel.points,
                  cursorHours,
                  panel.toleranceHours,
                  (point) => point[0]
                );
          const observation = match.observation;
          const isAssay = observation !== null && 'quality' in observation;
          return {
            code: panel.code,
            name: panel.name,
            unit: isAssay ? (observation.unit ?? panel.unit) : panel.unit,
            value: match.withinTolerance
              ? isAssay
                ? observation.value
                : (observation?.[1] ?? null)
              : null,
            observationHours: match.observationHours,
            nearby: match.withinTolerance,
            slot,
            quality: !match.withinTolerance
              ? undefined
              : isAssay
                ? observation.quality
                : panel.qualities[match.observationIndex],
            reported: match.withinTolerance && isAssay ? observation.reported : undefined,
          };
        });

  return (
    <div className="@container">
      {/* biome-ignore lint/a11y/noStaticElementInteractions: pointer tracking positions a decorative hover card; every chart remains keyboard-readable by name. */}
      <div
        ref={containerRef}
        className="relative"
        onMouseMove={trackPointer}
        onMouseLeave={clear}
        data-testid="metric-panel-grid"
      >
        {failedCount > 0 && (
          <div
            className="mb-4 flex items-center gap-2 rounded-md border border-error/40 bg-error-bg px-2.5 py-2 text-sm text-error"
            data-testid="panel-failure-banner"
          >
            <IconAlertTriangle aria-hidden="true" className="size-4 shrink-0" />
            <span>
              <b className="font-medium">
                {failedCount} of {countLabel(panels.length, 'panel')} failed
                to draw.
              </b>{' '}
              The rest are current.
            </span>
            <span className="flex-1" />
            <Button variant="ghost" size="sm" className="text-error" onClick={retryFailed}>
              <IconRefresh aria-hidden="true" />
              Retry {pluralize(failedCount, 'failed panel')}
            </Button>
          </div>
        )}
        <div className={PANEL_GRID_CLASS}>
          {panels.map((panel, slot) => (
            <MetricPanelBoundary
              // The token is in the key so a retry remounts the boundary: a boundary that has caught
              // keeps its state until it is replaced, and replacing it gives the panel a fresh chart.
              key={`${panel.code}-${retryTokens.get(panel.code) ?? 0}`}
              metricName={panel.name}
              slotColor={slotColor(slot)}
              unit={panel.unit}
              onErrorChange={(error) => markFailed(panel.code, error !== null)}
            >
              <MetricPanel
                groupId={groupId}
                footnote={originLabel ? `${originLabel} · ${panel.footnote}` : panel.footnote}
                chart={charts[slot]}
                titleDetail={`Acquisition ${panel.descriptor.acquisition.id}`}
                onCursorChange={setCursorHours}
                onZoomChange={onZoomChange}
                onExportPng={() => onExportPanel(slot)}
                onViewAsTable={onViewAsTable && (() => onViewAsTable(slot))}
                onYScaleChange={
                  onMetricScaleChange &&
                  ((scale) => onMetricScaleChange([panel.metricCode], scale))
                }
              />
            </MetricPanelBoundary>
          ))}
        </div>
        {cursorHours !== null && pointer && rows.length > 0 && (
          <MetricHoverCard
            hours={cursorHours}
            clockOriginMs={clockOriginMs}
            rows={rows}
            slotColor={slotColor}
            position={pointer}
          />
        )}
      </div>
    </div>
  );
}
