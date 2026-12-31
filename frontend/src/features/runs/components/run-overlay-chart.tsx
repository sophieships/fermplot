import { useId, useMemo } from 'react';
import type { ChartWindow } from '@/components/charts/chart-window';
import { excludedNotes } from '@/components/charts/figure-menu';
import type { YAxisScale } from '@/components/charts/metric-panel-option';
import { RUN_CHART_HEIGHT_CLASS } from '@/components/charts/run-chart-height';
import { runEventMarkers } from '@/components/charts/run-event-markers';
import { runTimeSeriesLogOmissions } from '@/components/charts/run-time-series-options';
import { SeriesSwatch } from '@/components/charts/series-swatch';
import { Skeleton } from '@/components/ui/skeleton';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { buildRunMetricPanels, runPanelGroups } from '@/features/runs/lib/run-panel-data';
import type {
  KindedRunEventSummary,
  RunAssayResult,
  RunDataResponse,
  RunDataVariable,
} from '@/lib/api/endpoints/runs';
import type { SampleRead } from '@/lib/api/endpoints/samples';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import { countLabel } from '@/lib/count-label';
import { dynamic } from '@/lib/dynamic';
import {
  assayPlotKey,
  seriesCanUseRunAnnotations,
  seriesCoordinateKey,
} from '@/lib/series-identity';
import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import type { AxisId, PlotLayout } from '@/lib/validation/plot-layout.schema';
import { readingInspector } from './reading-inspector';

const RunTimeSeriesChart = dynamic(
  () =>
    import('@/components/charts/run-time-series-chart').then((module) => module.RunTimeSeriesChart),
  {
    loading: () => (
      <div className={RUN_CHART_HEIGHT_CLASS}>
        <Skeleton className="size-full" />
      </div>
    ),
  }
);

interface RunOverlayChartProps {
  runName?: string;
  data: RunDataResponse;
  variables: readonly RunDataVariable[];
  assayResults: RunAssayResult[];
  samples: SampleRead[];
  events?: readonly KindedRunEventSummary[];
  slotColor: (slot: number) => string;
  /** Colour slot by series id or assay group key, from `seriesColorSlots`. */
  seriesSlots: ReadonlyMap<string, number>;
  onZoomChange?: (window: ChartWindow | null) => void;
  logMetrics?: ReadonlySet<string>;
  onMetricScaleChange?: (codes: readonly string[], scale: YAxisScale) => void;
  zoom?: { domain: ChartWindow; window: ChartWindow | null } | null;
  /** The x span of the Panels view, by coordinate group key. */
  xDomains?: ReadonlyMap<string, ChartWindow>;
}

export function RunOverlayChart({
  data,
  runName = data.run_id,
  variables,
  assayResults,
  samples,
  events,
  slotColor,
  seriesSlots,
  onZoomChange,
  logMetrics,
  onMetricScaleChange,
  zoom,
  xDomains,
}: RunOverlayChartProps) {
  const headingIdBase = useId();
  // ECharts replaces its drag controller when the option changes. Keep the plotted
  // inputs stable while only the visible window moves.
  const { seriesGroups, metricNames } = useMemo(() => {
    const assays = assaySeriesForSnapshot(assayResults, samples);
    const codes = [
      ...new Set([
        ...variables.map((entry) => entry.variable_name),
        ...assays.series.map((entry) => entry.metricCode),
      ]),
    ];
    const metricNames = new Map(
      variables.map((variable) => [
        variable.series_id,
        metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null),
      ])
    );
    for (const result of assayResults) {
      if (result.descriptor)
        metricNames.set(
          assayPlotKey(result.descriptor),
          metricNameWithoutUnit(result.metric_display_name, result.descriptor.unit_symbol)
        );
    }
    const panels = buildRunMetricPanels(
      { ...data, variables: [...variables] },
      codes,
      assays,
      1000
    );
    return { seriesGroups: runPanelGroups(panels), metricNames };
  }, [data, variables, assayResults, samples]);
  const groups = useMemo(
    () =>
      seriesGroups.map((group) => {
        const byUnit = new Map<string, typeof group.panels>();
        for (const panel of group.panels) {
          const key = JSON.stringify([panel.descriptor.unit_id, panel.descriptor.unit_symbol]);
          byUnit.set(key, [...(byUnit.get(key) ?? []), panel]);
        }
        const axes = [...byUnit.values()].slice(0, 2);
        const selected = new Set(axes.flat().map((panel) => panel.code));
        const leftBehind = group.panels.filter((panel) => !selected.has(panel.code));
        const layout: PlotLayout = {
          axes: axes.map((axis, index) => ({
            id: (index + 1) as 1 | 2,
            unit: axis[0].unit,
            variables: axis.map((panel) => panel.code),
          })),
          hidden: leftBehind.map((panel) => panel.code),
        };
        const groupEvents = seriesCanUseRunAnnotations(group.descriptor) ? events : [];
        const groupVariables = variables.filter(
          (variable) => seriesCoordinateKey(variable.descriptor) === group.key
        );
        const groupAssays = assayResults.filter(
          (result) =>
            result.descriptor &&
            seriesCoordinateKey(result.descriptor) === group.key &&
            selected.has(assayPlotKey(result.descriptor))
        );
        const times = [
          ...new Set(
            axes
              .flat()
              .flatMap((panel) => [
                ...panel.points.map(([hours]) => hours),
                ...panel.assayPoints.map((point) => point.hours),
              ])
          ),
        ].sort((left, right) => left - right);
        const plottedData = { ...data, variables: groupVariables, unified_time: times };
        // One scale per axis: two metrics sharing an axis but not a scale cannot be read
        // against each other, so an axis is logarithmic only when every member is.
        const axisInfo = axes.map((axis, index) => {
          const memberCodes = [...new Set(axis.map((panel) => panel.metricCode))];
          const logged = memberCodes.filter((code) => logMetrics?.has(code));
          return {
            id: (index + 1) as AxisId,
            memberCodes,
            names: [...new Set(axis.map((panel) => metricNames.get(panel.code)))].join(', '),
            unit: axis[0].unit,
            log: memberCodes.length > 0 && logged.length === memberCodes.length,
            mixed: logged.length > 0 && logged.length < memberCodes.length,
          };
        });
        const axisScales = new Map<AxisId, YAxisScale>(
          axisInfo.map((axis) => [axis.id, axis.log ? 'log' : 'linear'])
        );
        const groupOverlay = groupAssays.length > 0 ? { results: groupAssays, samples } : undefined;
        const logSummaries = runTimeSeriesLogOmissions(
          plottedData,
          layout,
          axisScales,
          groupOverlay
        );
        const labelOf = (axisId: AxisId) => {
          const axis = axisInfo.find((entry) => entry.id === axisId);
          return (axis?.unit ? formatUnitSymbol(axis.unit) : null) ?? axis?.names ?? '';
        };
        const omittedTotal = logSummaries.reduce((total, axis) => total + axis.omitted, 0);
        const logNotes: string[] = [];
        if (omittedTotal > 0) {
          const perAxis = logSummaries
            .filter((axis) => axis.omitted > 0)
            .map((axis) => `${labelOf(axis.axisId)}: ${axis.omitted}`)
            .join(', ');
          logNotes.push(
            `${countLabel(omittedTotal, 'nonpositive point')} not drawn on the log axis${
              logSummaries.length > 1 ? ` (${perAxis})` : ''
            }.`
          );
        }
        for (const axis of logSummaries) {
          if (axis.drawn === 0)
            logNotes.push(
              `No positive values on the ${labelOf(axis.axisId)} axis to draw on a log scale; switch it to Linear.`
            );
        }
        return {
          group,
          axes,
          leftBehind,
          layout,
          groupAssays,
          times,
          plottedData,
          axisInfo,
          axisScales,
          labelOf,
          logNotes,
          groupEvents,
        };
      }),
    [seriesGroups, metricNames, data, variables, assayResults, samples, logMetrics, events]
  );
  return (
    <div className="space-y-4" data-testid="run-overlay-chart">
      {groups.map((frame, groupIndex) => {
        const {
          group,
          axes,
          leftBehind,
          layout,
          groupAssays,
          times,
          plottedData,
          axisInfo,
          axisScales,
          labelOf,
          logNotes,
          groupEvents,
        } = frame;
        return (
          <section
            key={group.key}
            className="rounded-lg border bg-card px-3 py-2.5"
            aria-labelledby={`${headingIdBase}-${groupIndex}`}
          >
            <header className="flex flex-wrap items-center gap-x-3.5 gap-y-1">
              <span id={`${headingIdBase}-${groupIndex}`} className="text-sm font-medium">
                Overlay · {group.label}
              </span>
              <span className="flex-1" />
              {axes.map((_, index) => (
                <div key={index} className="flex items-center gap-1.5 text-xs">
                  {labelOf(axisInfo[index].id)} · {index === 0 ? 'left' : 'right'}
                  {onMetricScaleChange && (
                    <ToggleGroup
                      type="single"
                      value={axisInfo[index].log ? 'log' : 'linear'}
                      onValueChange={(value) =>
                        value &&
                        onMetricScaleChange(
                          axisInfo[index].memberCodes,
                          value === 'log' ? 'log' : 'linear'
                        )
                      }
                      variant="segmented"
                      aria-label={`${axisInfo[index].names} y axis scale`}
                      title={
                        axisInfo[index].mixed
                          ? `Log applies to every metric on this axis: ${axisInfo[index].names}`
                          : undefined
                      }
                    >
                      <ToggleGroupItem value="linear">Linear</ToggleGroupItem>
                      <ToggleGroupItem value="log">Log</ToggleGroupItem>
                    </ToggleGroup>
                  )}
                </div>
              ))}
            </header>
            <ul
              className="mt-1 flex flex-wrap gap-x-3.5 gap-y-1 text-xs"
              aria-label="Legend"
              data-testid="overlay-legend"
            >
              {axes.flatMap((axis, index) =>
                axis.map((panel) => (
                  <li key={panel.code} className="flex items-center gap-1.5">
                    <SeriesSwatch
                      shape={panel.chartPoints.length > 0 ? 'line' : 'dot'}
                      color={slotColor(seriesSlots.get(panel.code) ?? 0)}
                    />
                    {panel.name}
                    {axes.length > 1 && (
                      <span className="text-muted-foreground">
                        {index === 0 ? 'left' : 'right'}
                      </span>
                    )}
                  </li>
                ))
              )}
            </ul>
            <RunTimeSeriesChart
              data={plottedData}
              inspect={readingInspector(
                axes,
                (_, index) => axisInfo[index].log,
                xDomains?.get(group.key) ?? [times[0], times[times.length - 1]],
                seriesCanUseRunAnnotations(group.descriptor)
                  ? runEventMarkers(plottedData, events)
                  : []
              )}
              figureTitle={[runName, 'Overlay ' + (groupIndex + 1), group.label].join(' · ')}
              notes={[
                ...logNotes,
                ...axes
                  .flat()
                  .flatMap((panel) =>
                    [
                      panel.footnote,
                      ...excludedNotes(
                        [
                          ...data.quality_exclusions,
                          ...data.eligibility_exclusions,
                          ...data.assay_quality_exclusions,
                          ...data.assay_eligibility_exclusions,
                        ],
                        panel.metricCode,
                        panel.descriptors,
                        runName
                      ),
                    ].map((note) => panel.name + ' · ' + note)
                  ),
              ]}
              layout={layout}
              assayResults={groupAssays}
              samples={samples}
              runClock={seriesCanUseRunAnnotations(group.descriptor)}
              events={groupEvents}
              onZoomChange={groups.length === 1 ? onZoomChange : undefined}
              axisScales={axisScales}
              showLegend={false}
              xDomain={zoom?.domain ?? xDomains?.get(group.key)}
              visibleWindow={
                onZoomChange && groups.length === 1 ? (zoom?.window ?? null) : undefined
              }
              seriesSlots={seriesSlots}
            />
            {logNotes.length > 0 && (
              <p
                className="mt-1.5 text-xs text-muted-foreground"
                data-testid="overlay-log-omission-note"
              >
                {logNotes.join(' ')}
              </p>
            )}
            {leftBehind.length > 0 && (
              <p className="mt-1.5 text-xs text-muted-foreground">
                {`${leftBehind.map((panel) => panel.name).join(', ')} remain in Panels view.`}
              </p>
            )}
          </section>
        );
      })}
    </div>
  );
}
