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
  cohortPanelFootnote,
  cohortUnitNote,
  sampleAtHours,
} from '@/features/comparison/lib/compare-cohort';
import { MetricHoverCard, type MetricHoverRow } from '@/features/runs/components/metric-hover-card';
import { MetricPanelBoundary } from '@/features/runs/components/metric-panel-boundary';
import { formatUnitSymbol } from '@/lib/units';

/**
 * Columns come from the *container*, not the viewport.
 *
 * Two at 1440 and at 1024, one at 375, which is the design's grid — Compare puts six
 * overlaid series on a panel and they need the width that Run detail's third column
 * spends. The stop is deliberately under the design's 920px content width, because a
 * container query measures the box before the grid's own gutter comes out of it.
 */
export const COHORT_GRID_CLASS = 'grid gap-4 grid-cols-1 @[700px]:grid-cols-2';

const HOVER_CARD_WIDTH_PX = 304;
const HOVER_CARD_MARGIN_PX = 8;
const HOVER_CARD_OFFSET_PX = 12;

interface CohortPanelGridProps {
  panels: readonly CohortPanel[];
  /** One per grid, so two Compare tabs cannot link their cursors to each other. */
  groupId: string;
  xDomain: [number, number];
  xMode: RunTimeAxisMode;
  /** Epoch ms of x = 0. Zero in clock mode, where x is already hours since the epoch. */
  runStartMs: number | null;
  eventBands: readonly MetricPanelEventBand[];
  units: UnitReconciliation;
  slotColor: (slot: number) => string;
  onExportPanel: (code: string) => void;
  onExportCsv: (code: string) => void;
  onViewAsTable: (code: string) => void;
}

/**
 * One panel per metric, every cohort run on each, and one cursor across all of it (#569).
 *
 * The panels are joined into an ECharts group, which is what makes the axis pointer and
 * the zoom follow from any one of them to the rest. The reading that goes with the cursor
 * is this component's and not each chart's: one card listing every run at that t, because
 * six ECharts tooltips for one cursor is six answers to one question.
 *
 * No virtualisation. The cohort caps at twelve metrics and the panels are fixed height, so
 * the worst case is twelve cards — and a virtualised grid would recycle exactly the chart
 * instances the connected group is holding the cursor and the zoom in.
 */
export function CohortPanelGrid({
  panels,
  groupId,
  xDomain,
  xMode,
  runStartMs,
  eventBands,
  units,
  slotColor,
  onExportPanel,
  onExportCsv,
  onViewAsTable,
}: CohortPanelGridProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<{ left: number; top: number } | null>(null);
  /** Which panel the pointer is over, so one card describes one metric. */
  const [hoveredCode, setHoveredCode] = useState<string | null>(null);
  // One token per metric code, not one for the grid: remounting is what gives a broken
  // panel a fresh chart instance, and a grid-wide token would throw away every healthy
  // panel's instance — and the reader's zoom with it — to retry the one that broke.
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

  // One object per panel, rebuilt only when the figure changes. Moving the cursor
  // re-renders this grid, and a fresh `chart` prop each time would rebuild every panel's
  // ECharts option — and, through `onEvents`, the instance itself.
  const charts = useMemo(
    () =>
      panels.map((panel) => ({
        metricName: panel.name,
        unit: panel.unit,
        series: panel.series.map((entry) => ({
          key: entry.runId,
          name: entry.runName,
          slot: entry.slot,
          dashed: entry.dashed,
          points: entry.points,
          assayPoints: entry.assayPoints,
        })),
        events: [],
        eventBands,
        productionBand: null,
        xDomain,
        yDomain: panel.yDomain,
        xMode,
        runStartMs,
      })),
    [panels, eventBands, xDomain, xMode, runStartMs]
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
    setHoveredCode(null);
  }, []);

  const hovered = panels.find((panel) => panel.code === hoveredCode) ?? null;
  const rows: MetricHoverRow[] =
    hovered === null || cursorHours === null
      ? []
      : hovered.series.map((entry) => {
          const sample = sampleAtHours(entry.samples, cursorHours);
          return {
            // The run is the row here, so the run id is what keys it.
            code: entry.runId,
            name: entry.runName,
            unit: hovered.unit,
            value: sample?.value ?? null,
            slot: entry.slot,
            // Compare's points carry the server's own per-point flag, unlike the run
            // page's curated series — so the glyph here asserts a check that was run.
            quality: sample?.quality,
          };
        });

  return (
    <div className="@container">
      {/* biome-ignore lint/a11y/noStaticElementInteractions: the handlers only place the
          hover card the panels below already describe — the reading itself is reachable
          from each panel's own "View as table", and every control inside is focusable. */}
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
        <div className={COHORT_GRID_CLASS}>
          {panels.map((panel, index) => {
            const unitNote = cohortUnitNote(panel, units);
            return (
              <MetricPanelBoundary
                // The token is in the key so a retry remounts the boundary, which is also
                // what gives the panel a fresh chart instance. Per code, so a panel that
                // never failed keeps the one it has — and the reader's zoom with it.
                key={`${panel.code}-${retryTokens.get(panel.code) ?? 0}`}
                metricName={panel.name}
                slotColor="transparent"
                unit={panel.unit}
                onErrorChange={(error) => markFailed(panel.code, error !== null)}
              >
                {/* biome-ignore lint/a11y/noStaticElementInteractions: the handler only
                    records which panel the pointer is over, for the card the grid renders;
                    every control inside the panel is focusable in its own right. */}
                <div onMouseEnter={() => setHoveredCode(panel.code)}>
                  <MetricPanel
                    groupId={groupId}
                    chart={charts[index]}
                    // Colour is the run on this screen, so the panel header wears none.
                    showSlotSwatch={false}
                    titleMeta={
                      <span className="shrink-0 text-xs whitespace-nowrap text-muted-foreground">
                        · <span className="font-mono tabular-nums">{panel.series.length}</span>{' '}
                        {panel.series.length === 1 ? 'run' : 'runs'}
                      </span>
                    }
                    plotLabel={`${panel.name} for ${panel.series.length} runs against the shared time axis`}
                    footnote={
                      <>
                        {cohortPanelFootnote(panel)}
                        {unitNote && <> · {unitNote}</>}
                      </>
                    }
                    onCursorChange={setCursorHours}
                    onExportPng={() => onExportPanel(panel.code)}
                    onExportCsv={() => onExportCsv(panel.code)}
                    exportCsvLabel={`Export CSV, ${panel.series.length} ${
                      panel.series.length === 1 ? 'run' : 'runs'
                    }`}
                    onViewAsTable={() => onViewAsTable(panel.code)}
                  />
                </div>
              </MetricPanelBoundary>
            );
          })}
        </div>
        {cursorHours !== null && pointer && rows.length > 0 && hovered && (
          <MetricHoverCard
            hours={cursorHours}
            runStartMs={runStartMs}
            xMode={xMode}
            // The subtitle below names the metric and its unit; a row is a run, and
            // repeating the unit on each of them says the same thing six times.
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
