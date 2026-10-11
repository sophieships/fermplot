'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { useCallback, useMemo, useRef, useState } from 'react';
import { MetricPanel } from '@/components/charts/metric-panel';
import type {
  MetricPanelEventBand,
  RunTimeAxisMode,
} from '@/components/charts/metric-panel-option';
import { Button } from '@/components/ui/button';
import type { UnitReconciliation } from '@/features/comparison/hooks/use-comparison-params';
import {
  type CohortPanel,
  cohortCoordinateDomain,
  cohortPanelFootnote,
  cohortUnitNote,
} from '@/features/comparison/lib/compare-cohort';
import { cohortPanelXAxisName } from '@/features/comparison/lib/compare-alignment';
import { MetricHoverCard, type MetricHoverRow } from '@/features/runs/components/metric-hover-card';
import { MetricPanelBoundary } from '@/features/runs/components/metric-panel-boundary';
import { countLabel, pluralize } from '@/lib/count-label';
import { nearestTemporalObservation } from '@/lib/temporal-nearest';
import { formatUnitSymbol } from '@/lib/units';

// Container query, not viewport. The stop is under the design's 920px content width
// because the container is measured before the grid's own gutter comes out of it.
export const COHORT_GRID_CLASS = 'grid gap-4 grid-cols-1 @[700px]:grid-cols-2';

// Wider than a run panel's card: a cohort row carries a run name as well as a value.
const HOVER_CARD_WIDTH_PX = 360;
const HOVER_CARD_MARGIN_PX = 8;
const HOVER_CARD_OFFSET_PX = 12;

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

interface CohortPanelGridProps {
  panels: readonly CohortPanel[];
  cohortRunCount: number;
  /** One per grid, so two Compare tabs cannot link their cursors to each other. */
  groupId: string;
  xDomain: [number, number];
  xMode: RunTimeAxisMode;
  clockOriginMs: number | null;
  eventBands: readonly MetricPanelEventBand[];
  units: UnitReconciliation;
  slotColor: (slot: number) => string;
  onExportPanel: (code: string) => void;
  onExportCsv: (code: string) => void;
  onViewAsTable: (code: string) => void;
}

/**
 * One panel per metric in one ECharts group. No virtualisation: a virtualised grid would
 * recycle the chart instances the group holds the cursor and the zoom in.
 */
export function CohortPanelGrid({
  panels,
  cohortRunCount,
  groupId,
  xDomain,
  xMode,
  clockOriginMs,
  eventBands,
  units,
  slotColor,
  onExportPanel,
  onExportCsv,
  onViewAsTable,
}: CohortPanelGridProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<{ left: number; top: number } | null>(null);
  const [hoveredCode, setHoveredCode] = useState<string | null>(null);
  // One token per metric code: a grid-wide token would remount every healthy panel and drop the reader's zoom.
  const [retryTokens, setRetryTokens] = useState<ReadonlyMap<string, number>>(new Map());
  const [failed, setFailed] = useState<ReadonlySet<string>>(new Set());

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

  // Rebuilt only when the figure changes: a fresh `chart` prop on every cursor move rebuilds
  // every panel's ECharts option and, through `onEvents`, the instance.
  const charts = useMemo(
    () =>
      panels.map((panel) => ({
        metricName: panel.name,
        unit: panel.unit,
        series: panel.series.map((entry) => ({
          key: entry.seriesId,
          name: entry.seriesName,
          slot: entry.slot,
          dashed: entry.dashed,
          points: entry.points,
          gapSpans: entry.gapSpans,
          assayPoints: entry.assayPoints,
          flaggedPoints: entry.flaggedPoints,
        })),
        // Ignored beside `series`, which carries each run's own.
        flaggedPoints: [],
        events: [],
        eventBands: panel.canUseRunAnnotations ? eventBands : [],
        productionBand: null,
        xDomain: cohortCoordinateDomain(panels, panel.coordinateKey) ?? xDomain,
        yDomain: panel.yDomain,
        xMode,
        xAxisName: cohortPanelXAxisName(panel),
        clockOriginMs,
      })),
    [panels, eventBands, xDomain, xMode, clockOriginMs]
  );

  // The card is placed inside the hovered panel's own column: hanging it off the cursor alone
  // put a twelve-row card over the neighbouring panel, which is the one the shared crosshair
  // exists to be read against.
  const trackPointer = useCallback((event: React.MouseEvent<HTMLDivElement>) => {
    const box = containerRef.current?.getBoundingClientRect();
    if (!box) return;
    const target = event.target as Element | null;
    const panel = target?.closest<HTMLElement>('[data-panel-code]') ?? null;
    setHoveredCode(panel?.dataset.panelCode ?? null);
    if (!panel) {
      setPointer(null);
      return;
    }
    const column = panel.getBoundingClientRect();
    const cursorX = event.clientX - box.left;
    const cursorY = event.clientY - box.top;
    const columnLeft = column.left - box.left;
    const columnRight = column.right - box.left;
    const rightOfCursor = cursorX + HOVER_CARD_OFFSET_PX;
    const left =
      rightOfCursor + HOVER_CARD_WIDTH_PX <= columnRight
        ? rightOfCursor
        : cursorX - HOVER_CARD_OFFSET_PX - HOVER_CARD_WIDTH_PX;
    const height = cardRef.current?.offsetHeight ?? 0;
    const belowCursor = cursorY + HOVER_CARD_OFFSET_PX;
    const top =
      belowCursor + height <= box.height - HOVER_CARD_MARGIN_PX
        ? belowCursor
        : cursorY - HOVER_CARD_OFFSET_PX - height;
    setPointer({
      left: clamp(left, columnLeft, Math.max(columnRight - HOVER_CARD_WIDTH_PX, columnLeft)),
      top: clamp(top, HOVER_CARD_MARGIN_PX, Math.max(box.height - height, HOVER_CARD_MARGIN_PX)),
    });
  }, []);

  const clear = useCallback(() => {
    setCursorHours(null);
    setPointer(null);
    setHoveredCode(null);
  }, []);

  const hovered = panels.find((panel) => panel.code === hoveredCode) ?? null;
  const rows: MetricHoverRow[] =
    hovered === null || cursorHours === null
      ? []
      : hovered.series.map((entry) => {
          const match = nearestTemporalObservation(
            entry.samples,
            cursorHours,
            entry.toleranceHours,
            (sample) => sample.hours
          );
          const sample = match.observation;
          return {
            code: entry.seriesId,
            name: entry.seriesName,
            unit: hovered.unit,
            value: match.withinTolerance ? (sample?.value ?? null) : null,
            observationHours: match.observationHours,
            nearby: match.withinTolerance,
            slot: entry.slot,
            quality: match.withinTolerance ? sample?.quality : undefined,
          };
        });

  return (
    <div className="@container">
      {/* biome-ignore lint/a11y/noStaticElementInteractions: the handlers only place the hover
          card; every control inside is focusable. */}
      <div
        ref={containerRef}
        className="relative"
        onMouseMove={trackPointer}
        onMouseLeave={clear}
        data-testid="cohort-panel-grid"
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
        <div className={COHORT_GRID_CLASS}>
          {panels.map((panel, index) => {
            const unitNote = cohortUnitNote(panel, units);
            const runCount = new Set(panel.series.map((entry) => entry.runId)).size;
            return (
              <MetricPanelBoundary
                key={`${panel.code}-${retryTokens.get(panel.code) ?? 0}`}
                metricName={panel.name}
                slotColor="transparent"
                unit={panel.unit}
                onErrorChange={(error) => markFailed(panel.code, error !== null)}
              >
                <div data-panel-code={panel.code}>
                  <MetricPanel
                    groupId={`${groupId}-${panel.coordinateKey}`}
                    chart={charts[index]}
                    showSlotSwatch={false}
                    titleMeta={
                      runCount !== cohortRunCount && (
                        <span className="shrink-0 text-xs whitespace-nowrap text-muted-foreground">
                          · <span className="font-mono tabular-nums">{runCount}</span> of{' '}
                          <span className="font-mono tabular-nums">{cohortRunCount}</span>{' '}
                          {pluralize(cohortRunCount, 'run')}
                        </span>
                      )
                    }
                    plotLabel={`${panel.name}: ${panel.series.length} independent series in ${countLabel(runCount, 'run')} against ${panel.coordinateLabel}`}
                    footnote={
                      <>
                        {cohortPanelFootnote(panel)} · {panel.coordinateLabel}
                        {unitNote && <> · {unitNote}</>}
                      </>
                    }
                    onCursorChange={setCursorHours}
                    onExportPng={() => onExportPanel(panel.code)}
                    onExportCsv={() => onExportCsv(panel.code)}
                    exportCsvLabel={`Export CSV, ${countLabel(runCount, 'run')}`}
                    onViewAsTable={() => onViewAsTable(panel.code)}
                  />
                </div>
              </MetricPanelBoundary>
            );
          })}
        </div>
        {cursorHours !== null && pointer && rows.length > 0 && hovered && (
          <MetricHoverCard
            ref={cardRef}
            hours={cursorHours}
            clockOriginMs={clockOriginMs}
            xMode={xMode}
            widthPx={HOVER_CARD_WIDTH_PX}
            showRowUnits={false}
            subtitle={
              <>
                {hovered.name}
                {formatUnitSymbol(hovered.unit) && (
                  <span className="ml-1 font-mono font-normal text-muted-foreground">
                    {formatUnitSymbol(hovered.unit)}
                  </span>
                )}
              </>
            }
            rows={rows}
            slotColor={slotColor}
            position={pointer}
          />
        )}
      </div>
    </div>
  );
}
