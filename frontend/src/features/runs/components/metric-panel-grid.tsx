'use client';

import { useCallback, useRef, useState } from 'react';
import { MetricPanel } from '@/components/charts/metric-panel';
import type {
  MetricPanelAssayPoint,
  MetricPanelPhaseBand,
  RunTimeAxisMode,
} from '@/components/charts/metric-panel-option';
import type { RunEventMarker } from '@/components/charts/run-event-markers';
import {
  MetricHoverCard,
  type MetricHoverRow,
} from '@/features/runs/components/metric-hover-card';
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
 * The stops are the design's content widths: 1152 → 3 columns, 920 → 2, 343 → 1.
 */
const GRID_CLASS = 'grid gap-4 grid-cols-1 @[700px]:grid-cols-2 @[1080px]:grid-cols-3';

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
}: MetricPanelGridProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<{ left: number; top: number } | null>(null);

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
            panel.points.length === 0
              ? nearestAssay(panel.assayPoints, cursorHours)
              : undefined;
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
      <div
        ref={containerRef}
        className="relative"
        onMouseMove={trackPointer}
        onMouseLeave={clear}
        data-testid="metric-panel-grid"
      >
        <div className={GRID_CLASS}>
          {panels.map((panel, slot) => (
            <MetricPanel
              key={panel.code}
              groupId={groupId}
              footnote={panel.footnote}
              chart={{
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
              }}
              onCursorChange={setCursorHours}
              onExportPng={() => onExportPanel(slot)}
              onViewAsTable={onViewAsTable && (() => onViewAsTable(slot))}
            />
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
