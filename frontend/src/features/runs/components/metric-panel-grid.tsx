'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { useCallback, useMemo, useRef, useState } from 'react';
import type { ChartWindow } from '@/components/charts/chart-window';
import { MetricPanel } from '@/components/charts/metric-panel';
import type {
  MetricPanelAssayPoint,
  MetricPanelPhaseBand,
  RunTimeAxisMode,
} from '@/components/charts/metric-panel-option';
import type { RunEventMarker } from '@/components/charts/run-event-markers';
import { Button } from '@/components/ui/button';
import { MetricHoverCard, type MetricHoverRow } from '@/features/runs/components/metric-hover-card';
import { MetricPanelBoundary } from '@/features/runs/components/metric-panel-boundary';
import { valueAtHours } from '@/features/runs/lib/run-panel-data';

/** One panel's worth of data, already resolved from the run's response. */
export interface MetricPanelSpec {
  code: string;
  name: string;
  unit: string | null;
  points: [number, number | null][];
  assayPoints: MetricPanelAssayPoint[];
  footnote: string;
}

interface MetricPanelGridProps {
  panels: readonly MetricPanelSpec[];
  /** The `echarts.connect` group; one per grid, so two run pages cannot link to each other. */
  groupId: string;
  xDomain: [number, number];
  xMode: RunTimeAxisMode;
  runStartMs: number | null;
  events: readonly RunEventMarker[];
  productionBand: MetricPanelPhaseBand | null;
  slotColor: (slot: number) => string;
  onExportPanel: (slot: number) => void;
  /** Absent while the table sheet has nothing to show; the menu item disables itself. */
  onViewAsTable?: (slot: number) => void;
  onZoomChange?: (window: ChartWindow | null) => void;
}

/** The hover card's own width, and the margin it keeps from the grid's edges. */
const HOVER_CARD_WIDTH_PX = 304;
const HOVER_CARD_MARGIN_PX = 8;
const HOVER_CARD_OFFSET_PX = 12;

/**
 * Columns come from the *container*, not the viewport.
 *
 * The grid sits inside whatever the shell leaves it, and that is not a function of the
 * window alone — the sidebar is 240px at 1440 and an icon rail at 1024 (#577), and a
 * viewport-keyed breakpoint would put three panels in a 736px column the day the rail
 * lands. A container query asks the only question that matters: how wide is this box.
 *
 * The stops are 1080px → 3 columns, 700px → 2, below that 1 — deliberately under the
 * design's content widths (1152 / 920 / 343), because a container query measures the box
 * *before* the grid's own gutters and the page padding come out of it. A grid told to
 * break at 1152 would still be two columns inside the 1152px content column the design
 * draws three in. The numbers are the widths at which three and two panels stay at or
 * above the design's 313px plot, not the widths of the page.
 */
export const PANEL_GRID_CLASS = 'grid gap-4 grid-cols-1 @[700px]:grid-cols-2 @[1080px]:grid-cols-3';

/**
 * The panel grid, and the one cursor that runs across all of it.
 *
 * The panels are joined into an ECharts group, which is what makes the axis pointer and
 * the zoom follow from any one of them to the rest. The reading that goes with the cursor
 * is this component's, not each chart's: one card, positioned beside the pointer.
 */
export function MetricPanelGrid({
  panels,
  groupId,
  xDomain,
  xMode,
  runStartMs,
  events,
  productionBand,
  slotColor,
  onExportPanel,
  onViewAsTable,
  onZoomChange,
}: MetricPanelGridProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<{ left: number; top: number } | null>(null);
  // Which panels are currently showing their failure, so the banner above the grid can
  // count them. A Set, because a panel can recover and the count has to fall.
  const [failed, setFailed] = useState<ReadonlySet<string>>(new Set());
  // One token per metric code, not one for the grid. Remounting is what gives a broken
  // panel a fresh chart instance, and a single grid-wide token remounted all twelve --
  // throwing away every healthy panel's instance, and with it the reader's zoom and the
  // cursor they were holding, to retry the one that broke.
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

  // One object per panel, rebuilt only when the figure changes. Moving the cursor
  // re-renders this grid, and a fresh `chart` prop each time would rebuild every panel's
  // ECharts option — and, through `onEvents`, the instance itself.
  const charts = useMemo(
    () =>
      panels.map((panel, slot) => ({
        metricName: panel.name,
        unit: panel.unit,
        points: panel.points,
        assayPoints: panel.assayPoints,
        events,
        productionBand,
        xDomain,
        xMode,
        runStartMs,
        slot,
      })),
    [panels, events, productionBand, xDomain, xMode, runStartMs]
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
          // An offline metric has no curve; its nearest recorded value is an assay point,
          // and that one does carry a quality flag.
          const assay =
            panel.points.length === 0 ? nearestAssay(panel.assayPoints, cursorHours) : undefined;
          return {
            code: panel.code,
            name: panel.name,
            unit: panel.unit,
            value: assay ? assay.value : valueAtHours(panel.points, cursorHours),
            slot,
            quality: assay?.quality,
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
                {failedCount} of {panels.length} {panels.length === 1 ? 'panel' : 'panels'} failed
                to draw.
              </b>{' '}
              The rest are current.
            </span>
            <span className="flex-1" />
            <Button variant="ghost" size="sm" className="text-error" onClick={retryFailed}>
              <IconRefresh aria-hidden="true" />
              Retry {failedCount === 1 ? 'failed panel' : 'failed panels'}
            </Button>
          </div>
        )}
        <div className={PANEL_GRID_CLASS}>
          {panels.map((panel, slot) => (
            <MetricPanelBoundary
              // The token is in the key so a retry remounts the boundary: an error boundary
              // that has caught keeps its state until it is reset or replaced, and replacing
              // it is also what gives the panel a fresh chart instance. Per code, so a
              // panel that never failed keeps the instance it has.
              key={`${panel.code}-${retryTokens.get(panel.code) ?? 0}`}
              metricName={panel.name}
              slotColor={slotColor(slot)}
              unit={panel.unit}
              onErrorChange={(error) => markFailed(panel.code, error !== null)}
            >
              <MetricPanel
                groupId={groupId}
                footnote={panel.footnote}
                chart={charts[slot]}
                onCursorChange={setCursorHours}
                onZoomChange={onZoomChange}
                onExportPng={() => onExportPanel(slot)}
                onViewAsTable={onViewAsTable && (() => onViewAsTable(slot))}
              />
            </MetricPanelBoundary>
          ))}
        </div>
        {cursorHours !== null && pointer && rows.length > 0 && (
          <MetricHoverCard
            hours={cursorHours}
            runStartMs={runStartMs}
            rows={rows}
            slotColor={slotColor}
            position={pointer}
          />
        )}
      </div>
    </div>
  );
}

/** The offline result nearest the cursor, for a metric that has no curve at all. */
function nearestAssay(
  points: readonly MetricPanelAssayPoint[],
  hours: number
): MetricPanelAssayPoint | undefined {
  let best: MetricPanelAssayPoint | undefined;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (const point of points) {
    const distance = Math.abs(point.hours - hours);
    if (distance < bestDistance) {
      best = point;
      bestDistance = distance;
    }
  }
  return best;
}
