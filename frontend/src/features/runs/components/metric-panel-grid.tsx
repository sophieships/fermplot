import type { EChartsInstance } from 'echarts-for-react';
import { useCallback, useMemo, useState } from 'react';
import type { ChartWindow } from '@/components/charts/chart-window';
import type { RunEventMarker } from '@/components/charts/event-label-placement';
import { excludedNotes, FigureGrid, type PanelContext } from '@/components/charts/figure-menu';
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
  type MetricPanelAssayPoint,
  type MetricPanelFlaggedPoint,
  type MetricPanelPhaseBand,
  panelGutterPx,
  type RunTimeAxisMode,
  type YAxisScale,
} from '@/components/charts/metric-panel-option';
import { eventLabelsAt } from '@/components/charts/run-event-markers';
import type { ChartGapSpan } from '@/lib/chart-rules';
import { useChartTheme } from '@/lib/chart-theme';
import { type SeriesDescriptor, seriesCanUseRunAnnotations } from '@/lib/series-identity';
import { nearestTemporalObservation } from '@/lib/temporal-nearest';
import type { Quality } from '@/lib/validation/common.schema';
import type { ObservationOrigin } from '@/lib/validation/series.schema';

export interface MetricPanelPlot {
  observationOrigins?: ObservationOrigin[];
  descriptors?: SeriesDescriptor[];
  pointNotes?: (string | null)[];
  cursorStops?: readonly number[];
  code: string;
  /** The metric this panel was built for; one metric can hold several panels. */
  metricCode: string;
  name: string;
  unit: string | null;
  points: [number, number | null][];
  // The hover card reads this by the matched point's own index into `points`, so a
  // shorter or differently ordered array names another point's quality.
  qualities?: Quality[];
  chartPoints: [number, number | null][];
  gapSpans: ChartGapSpan[];
  assayPoints: MetricPanelAssayPoint[];
  flaggedPoints: MetricPanelFlaggedPoint[];
  toleranceHours: number;
  footnote?: string;
}

export interface MetricPanelSpec extends MetricPanelPlot {
  descriptor: SeriesDescriptor;
  descriptors: SeriesDescriptor[];
  observationOrigins: ObservationOrigin[];
  qualities: Quality[];
  footnote: string;
}

interface MetricPanelGridProps {
  inspect?: (instance: EChartsInstance, slot: number) => React.ReactNode;
  panels: readonly MetricPanelPlot[];
  groupId: string;
  originLabel?: string;
  xDomain: [number, number];
  visibleWindow?: ChartWindow | null;
  xMode: RunTimeAxisMode;
  clockOriginMs: number | null;
  events: readonly RunEventMarker[];
  productionBand: MetricPanelPhaseBand | null;
  slotColor: (slot: number) => string;
  /** Colour slot by panel `code`, from `seriesColorSlots`. */
  seriesSlots: ReadonlyMap<string, number>;
  figure?: PanelContext;
  onViewAsTable?: (slot: number) => void;
  onZoomChange?: (window: ChartWindow | null) => void;
  logMetrics?: ReadonlySet<string>;
  onMetricScaleChange?: (codes: readonly string[], scale: YAxisScale) => void;
}

// Container query, not a viewport breakpoint: the sidebar is 240px at 1440 and a rail at
// 1024 (#577). The stops sit under the design's content widths (1152 / 920 / 343) because
// the box is measured before its gutters and the page padding come out of it.
export const PANEL_GRID_CLASS = 'grid gap-4 grid-cols-1 @[700px]:grid-cols-2 @[1080px]:grid-cols-3';

export function MetricPanelGrid({
  panels,
  inspect,
  groupId,
  originLabel,
  xDomain,
  visibleWindow,
  xMode,
  clockOriginMs,
  events,
  productionBand,
  slotColor,
  seriesSlots,
  figure,
  onViewAsTable,
  onZoomChange,
  logMetrics,
  onMetricScaleChange,
}: MetricPanelGridProps) {
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<HoverCardAnchor | null>(null);

  const { failedCount, markFailed, retryFailed, boundaryKey } = usePanelFailures(panels);

  // A fresh `chart` prop each render would rebuild every panel's ECharts option and,
  // through `onEvents`, the instance itself.
  const slotOf = useCallback(
    (panel: MetricPanelPlot, index: number) => seriesSlots.get(panel.code) ?? index,
    [seriesSlots]
  );
  const charts = useMemo(
    () =>
      panels.map((panel, index) => ({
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
        slot: slotOf(panel, index),
        yScale: (logMetrics?.has(panel.metricCode) ? 'log' : 'linear') as YAxisScale,
      })),
    [panels, events, productionBand, xDomain, xMode, clockOriginMs, logMetrics, slotOf]
  );

  const { mono } = useChartTheme();
  const gutterPx = useMemo(
    () => Math.max(...charts.map((chart) => panelGutterPx(chart, mono))),
    [charts, mono]
  );

  const trackPointer = useCallback((event: React.MouseEvent<HTMLDivElement>) => {
    setPointer({ x: event.clientX, y: event.clientY });
  }, []);

  const clear = useCallback(() => {
    setCursorHours(null);
    setPointer(null);
  }, []);

  const rows: MetricHoverRow[] =
    cursorHours === null
      ? []
      : panels.map((panel, index) => {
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
            slot: slotOf(panel, index),
            observation:
              match.withinTolerance && isAssay
                ? observationWithSameTime(
                    observation.observation,
                    panel.assayPoints,
                    observation.hours
                  )
                : undefined,
            pointNote: match.withinTolerance ? panel.pointNotes?.[match.observationIndex] : null,
            quality: !match.withinTolerance
              ? undefined
              : isAssay
                ? observation.quality
                : panel.qualities?.[match.observationIndex],
            reported: match.withinTolerance && isAssay ? observation.reported : undefined,
            censoring: match.withinTolerance && isAssay ? observation.censoring : undefined,
          };
        });

  return (
    <FigureGrid count={panels.length} name={`${figure?.name ?? 'run'}-panels`}>
      <div className="@container">
        <div
          className="relative"
          onMouseMove={trackPointer}
          onMouseLeave={clear}
          data-testid="metric-panel-grid"
        >
          <PanelFailureBanner
            failedCount={failedCount}
            panelCount={panels.length}
            onRetry={retryFailed}
          />
          <div className={PANEL_GRID_CLASS}>
            {panels.map((panel, slot) => (
              <MetricPanelBoundary
                key={boundaryKey(panel.code)}
                metricName={panel.name}
                slotColor={slotColor(slotOf(panel, slot))}
                unit={panel.unit}
                onErrorChange={(error) => markFailed(panel.code, error !== null)}
              >
                <MetricPanel
                  inspect={inspect && ((instance) => inspect(instance, slot))}
                  groupId={groupId}
                  footnote={originLabel ? `${originLabel} · ${panel.footnote}` : panel.footnote}
                  chart={charts[slot]}
                  pins={
                    panel.observationOrigins && {
                      origins: panel.observationOrigins,
                      runClock: panel.descriptors?.every(seriesCanUseRunAnnotations),
                    }
                  }
                  gutterPx={gutterPx}
                  titleDetail={
                    (panel.descriptors?.length ?? 0) > 1
                      ? `Acquisitions ${panel.descriptors?.map((entry) => entry.acquisition.id).join(', ')}`
                      : panel.descriptors?.[0] &&
                        `Acquisition ${panel.descriptors[0].acquisition.id}`
                  }
                  plotLabel={
                    panel.pointNotes &&
                    `${panel.name}${panel.unit ? ` (${panel.unit})` : ''} against elapsed hours`
                  }
                  cursorHours={cursorHours}
                  cursorStops={panel.cursorStops}
                  onInspect={setPointer}
                  onCursorChange={setCursorHours}
                  visibleWindow={visibleWindow}
                  onZoomChange={onZoomChange}
                  figureIndex={slot}
                  figure={
                    figure && {
                      name: figure.name,
                      notes: [
                        ...excludedNotes(
                          figure.exclusions,
                          panel.metricCode,
                          panel.descriptors ?? [],
                          figure.name
                        ),
                      ],
                      provenance: figure.provenance && {
                        ...figure.provenance,
                        series_descriptors: panel.descriptors,
                      },
                    }
                  }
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
              events={eventLabelsAt(events, cursorHours)}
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

/**
 * The row shows one observation per panel; a manual group can hold several at one time, so
 * the label counts the ones the row leaves out.
 */
function observationWithSameTime(
  label: string | undefined,
  points: readonly { hours: number }[],
  hours: number
): string | undefined {
  const others = points.filter((point) => point.hours === hours).length - 1;
  if (others === 0) return label;
  return [label, `+${others} more at this time`].filter(Boolean).join(' ');
}
