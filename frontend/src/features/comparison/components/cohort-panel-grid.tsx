import { useCallback, useMemo, useState } from 'react';
import { PANEL_Y_GUTTER_PX } from '@/components/charts/event-label-placement';
import { FigureGrid } from '@/components/charts/figure-menu';
import {
  type HoverCardAnchor,
  MetricHoverCard,
  type MetricHoverRow,
} from '@/components/charts/metric-hover-card';
import { MetricPanel } from '@/components/charts/metric-panel';
import {
  MetricPanelBoundary,
  PanelFailureBanner,
  usePanelFailures,
} from '@/components/charts/metric-panel-boundary';
import {
  type MetricPanelEventBand,
  metricPanelLogOmissions,
  panelEventMarkers,
  panelGutterPx,
  type RunTimeAxisMode,
  type YAxisScale,
} from '@/components/charts/metric-panel-option';
import { eventLabelsAt } from '@/components/charts/run-event-markers';
import type { CompareExports } from '@/features/comparison/hooks/use-compare-exports';
import type { UnitReconciliation } from '@/features/comparison/hooks/use-comparison-params';
import {
  type CohortPanel,
  cohortCoordinateDomain,
  cohortHoverRows,
  cohortPanelAlignedToEvent,
  cohortPanelFootnote,
  cohortPanelXAxisName,
  cohortUnitNote,
} from '@/features/comparison/lib/compare-cohort';
import { useChartTheme } from '@/lib/chart-theme';
import { countLabel, pluralize } from '@/lib/count-label';
import { formatCount } from '@/lib/format-number';
import { formatUnitSymbol } from '@/lib/units';
import type { ComparisonGroup } from '@/lib/validation/runs.schema';
import { treatmentPanelLayers } from '../lib/treatment-chart';

// Container query, not viewport. The stop is under the design's 920px content width
// because the container is measured before the grid's own gutter comes out of it.
// In two columns an odd last panel spans both, so 1 and 3 panels leave no empty cell.
export const COHORT_GRID_CLASS =
  'grid gap-4 grid-cols-1 @[700px]:grid-cols-2 @[700px]:[&>*:last-child:nth-child(odd)]:col-span-2';

// Wider than a run panel's card: a cohort row carries a run name as well as a value.
const COHORT_HOVER_CARD_WIDTH_PX = 360;

interface CohortPanelGridProps {
  panels: readonly CohortPanel[];
  cohortRunCount: number;
  group?: ComparisonGroup;
  /** One per grid, so two Compare tabs cannot link their cursors to each other. */
  groupId: string;
  xDomain: [number, number];
  xMode: RunTimeAxisMode;
  clockOriginMs: number | null;
  eventBands: readonly MetricPanelEventBand[];
  units: UnitReconciliation;
  slotColor: (slot: number) => string;
  /** Every other run is faded behind this one, in every panel. */
  highlightRunId: string | null;
  figure?: CompareExports['figure'];
  onExportCsv?: (code: string) => void;
  onViewAsTable: (code: string) => void;
}

/**
 * One panel per metric in one ECharts group. No virtualisation: a virtualised grid would
 * recycle the chart instances the group holds the cursor and the zoom in.
 */
// A series id names the metric, so two runs on one panel share it; the run id tells them apart.
function cohortSeriesKey(entry: { runId: string; seriesId: string }): string {
  return `${entry.runId}/${entry.seriesId}`;
}

export function CohortPanelGrid({
  panels,
  cohortRunCount,
  group = 'run',
  groupId,
  xDomain,
  xMode,
  clockOriginMs,
  eventBands,
  units,
  slotColor,
  highlightRunId,
  figure,
  onExportCsv,
  onViewAsTable,
}: CohortPanelGridProps) {
  const member = group === 'treatment' ? 'treatment' : 'run';
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<HoverCardAnchor | null>(null);
  const [hoveredCode, setHoveredCode] = useState<string | null>(null);
  const [logCodes, setLogCodes] = useState<ReadonlySet<string>>(() => new Set());

  const { failedCount, markFailed, retryFailed, boundaryKey } = usePanelFailures(panels);

  // Rebuilt only when the figure changes: a fresh `chart` prop on every cursor move rebuilds
  // every panel's ECharts option and, through `onEvents`, the instance.
  const linearCharts = useMemo(
    () =>
      panels.map((panel) => ({
        metricName: panel.name,
        unit: panel.unit,
        series: panel.series.map((entry) => ({
          key: cohortSeriesKey(entry),
          name: entry.seriesName,
          slot: entry.slot,
          dash: entry.dash,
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
        alignedToEvent: cohortPanelAlignedToEvent(panel),
        clockOriginMs,
      })),
    [panels, eventBands, xDomain, xMode, clockOriginMs]
  );
  // Built once per figure, so switching one panel's scale leaves every other panel's chart
  // object, and with it that panel's zoom, as it was.
  const logCharts = useMemo(
    () => linearCharts.map((chart) => ({ ...chart, yScale: 'log' as YAxisScale })),
    [linearCharts]
  );
  const extraSeries = useMemo(() => panels.map(treatmentPanelLayers), [panels]);
  // A log axis cannot draw a value at or below zero, so such a panel stays linear.
  const logUnavailableReasons = useMemo(
    () =>
      linearCharts.map((chart, index) => {
        if (panels[index].treatment && chart.yDomain && chart.yDomain[0] <= 0) {
          return 'Log needs all means, spread limits and visible run values above 0.';
        }
        const { omitted } = metricPanelLogOmissions(chart);
        return omitted === 0
          ? null
          : `Log needs values above 0; ${formatCount(omitted)} ${pluralize(omitted, 'point')} ${pluralize(omitted, 'is', 'are')} 0 or below.`;
      }),
    [linearCharts, panels]
  );
  const scales: YAxisScale[] = panels.map((panel, index) =>
    logCodes.has(panel.code) && logUnavailableReasons[index] === null ? 'log' : 'linear'
  );
  const charts = scales.map((scale, index) =>
    scale === 'log' ? logCharts[index] : linearCharts[index]
  );
  const { mono } = useChartTheme();
  const linearGutters = useMemo(
    () => linearCharts.map((chart) => panelGutterPx(chart, mono)),
    [linearCharts, mono]
  );
  const groupGutterPx = (coordinateKey: string) =>
    Math.max(
      ...panels.flatMap((panel, index) =>
        panel.coordinateKey === coordinateKey
          ? [scales[index] === 'log' ? PANEL_Y_GUTTER_PX : linearGutters[index]]
          : []
      )
    );
  const setPanelScale = useCallback((code: string, scale: YAxisScale) => {
    setLogCodes((current) => {
      const next = new Set(current);
      if (scale === 'log') next.add(code);
      else next.delete(code);
      return next;
    });
  }, []);

  // Apart from `charts`: a highlight change merges into the live panels and keeps their zoom.
  const dimmedSeriesKeys = useMemo(
    () =>
      new Set(
        highlightRunId === null
          ? []
          : panels.flatMap((panel) =>
              panel.series.filter((entry) => entry.runId !== highlightRunId).map(cohortSeriesKey)
            )
      ),
    [panels, highlightRunId]
  );

  // The card is placed inside the hovered panel's own column: hanging it off the cursor alone
  // put a twelve-row card over the neighbouring panel, which is the one the shared crosshair
  // exists to be read against.
  const trackPointer = useCallback((event: React.MouseEvent<HTMLDivElement>) => {
    const target = event.target as Element | null;
    const panel = target?.closest<HTMLElement>('[data-panel-code]') ?? null;
    setHoveredCode(panel?.dataset.panelCode ?? null);
    if (!panel) {
      setPointer(null);
      return;
    }
    const column = panel.getBoundingClientRect();
    setPointer({
      x: event.clientX,
      y: event.clientY,
      column: { left: column.left, right: column.right },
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
      : cohortHoverRows(hovered, cursorHours, (entry) => entry.seriesName);

  return (
    <FigureGrid count={panels.length} name={`${figure?.name ?? 'comparison'}-panels`}>
      <div className="@container">
        <div
          className="relative"
          onMouseMove={trackPointer}
          onMouseLeave={clear}
          data-testid="cohort-panel-grid"
        >
          <PanelFailureBanner
            failedCount={failedCount}
            panelCount={panels.length}
            onRetry={retryFailed}
          />
          <div className={COHORT_GRID_CLASS}>
            {panels.map((panel, index) => {
              const footnote = [cohortPanelFootnote(panel), cohortUnitNote(panel, units)]
                .filter((note) => note !== null)
                .join(' · ');
              const runCount = new Set(panel.series.map((entry) => entry.runId)).size;
              return (
                <MetricPanelBoundary
                  key={boundaryKey(panel.code)}
                  metricName={panel.name}
                  slotColor="transparent"
                  unit={panel.unit}
                  onErrorChange={(error) => markFailed(panel.code, error !== null)}
                >
                  <div data-panel-code={panel.code}>
                    <MetricPanel
                      groupId={`${groupId}-${panel.coordinateKey}`}
                      chart={charts[index]}
                      extraSeries={extraSeries[index]}
                      gutterPx={groupGutterPx(panel.coordinateKey)}
                      dimmedSeriesKeys={dimmedSeriesKeys}
                      showSlotSwatch={false}
                      titleMeta={
                        runCount !== cohortRunCount && (
                          <span className="shrink-0 text-xs whitespace-nowrap text-muted-foreground">
                            · <span className="font-mono tabular-nums">{runCount}</span> of{' '}
                            <span className="font-mono tabular-nums">{cohortRunCount}</span>{' '}
                            {pluralize(cohortRunCount, member)}
                          </span>
                        )
                      }
                      plotLabel={`${panel.name}: ${panel.treatment ? 'Run means for' : `${panel.series.length} independent series in`} ${countLabel(runCount, member)} against ${panel.coordinateLabel}`}
                      footnote={footnote}
                      cursorHours={
                        hovered?.coordinateKey === panel.coordinateKey ? cursorHours : null
                      }
                      onInspect={(anchor) => {
                        setHoveredCode(panel.code);
                        setPointer(anchor);
                      }}
                      onCursorChange={setCursorHours}
                      figureIndex={index}
                      figure={
                        figure && {
                          name: figure.name,
                          notes: [
                            ...(runCount === cohortRunCount
                              ? []
                              : [
                                  `${runCount} of ${cohortRunCount} ${pluralize(cohortRunCount, member)}`,
                                ]),
                            ...figure.panelNotes(panel),
                          ],
                          provenance: figure.provenance && {
                            ...figure.provenance,
                            series_descriptors: panel.series.flatMap(({ descriptor }) =>
                              descriptor ? [descriptor] : []
                            ),
                          },
                        }
                      }
                      onExportCsv={onExportCsv ? () => onExportCsv(panel.code) : undefined}
                      exportCsvLabel={`Export CSV, ${countLabel(panel.treatment?.lines.length ?? runCount, member)}`}
                      onViewAsTable={() => onViewAsTable(panel.code)}
                      onYScaleChange={(scale) => setPanelScale(panel.code, scale)}
                      logUnavailableReason={logUnavailableReasons[index]}
                    />
                  </div>
                </MetricPanelBoundary>
              );
            })}
          </div>
          {cursorHours !== null && pointer && rows.length > 0 && hovered && (
            <MetricHoverCard
              hours={cursorHours}
              clockOriginMs={clockOriginMs}
              xMode={xMode}
              widthPx={COHORT_HOVER_CARD_WIDTH_PX}
              showRowUnits={false}
              events={eventLabelsAt(
                panelEventMarkers(linearCharts[panels.indexOf(hovered)]),
                cursorHours
              )}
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
              anchor={pointer}
            />
          )}
        </div>
      </div>
    </FigureGrid>
  );
}
