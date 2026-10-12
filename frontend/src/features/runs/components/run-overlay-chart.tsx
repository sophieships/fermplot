'use client';

import dynamic from 'next/dynamic';
import { useId } from 'react';
import { metricNameWithoutUnit } from '@/features/runs/lib/plottable-metrics';
import type { ChartWindow } from '@/components/charts/chart-window';
import type { YAxisScale } from '@/components/charts/metric-panel-option';
import { RUN_CHART_HEIGHT_CLASS } from '@/components/charts/run-chart-height';
import { runTimeSeriesLogOmissions } from '@/components/charts/run-time-series-options';
import { Skeleton } from '@/components/ui/skeleton';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import {
  SEGMENTED_CLASS,
  SEGMENTED_ITEM_CLASS,
} from '@/features/runs/components/data-tab-controls';
import {
  assaySeriesForSnapshot,
  buildRunMetricPanels,
  runPanelGroups,
} from '@/features/runs/lib/run-panel-data';
import {
  descriptorIdentity,
  seriesCanUseRunAnnotations,
  seriesCoordinateKey,
} from '@/lib/series-identity';
import { formatUnitSymbol } from '@/lib/units';
import type { AxisId, PlotLayout } from '@/lib/validation/plot-layout.schema';
import type {
  RunDataResponse,
  RunDataVariable,
  RunEventSummary,
} from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { countLabel } from '@/lib/count-label';

const RunTimeSeriesChart = dynamic(
  () =>
    import('@/components/charts/run-time-series-chart').then((module) => module.RunTimeSeriesChart),
  { ssr: false, loading: () => <Skeleton className={`${RUN_CHART_HEIGHT_CLASS} w-full`} /> }
);

interface RunOverlayChartProps {
  data: RunDataResponse;
  variables: readonly RunDataVariable[];
  assayResults: AssayResultRead[];
  samples: SampleRead[];
  events?: readonly RunEventSummary[];
  slotColor: (slot: number) => string;
  onZoomChange?: (window: ChartWindow | null) => void;
  logMetrics?: ReadonlySet<string>;
  onMetricScaleChange?: (codes: readonly string[], scale: YAxisScale) => void;
  /** The x span of the Panels view, by coordinate group key. */
  xDomains?: ReadonlyMap<string, ChartWindow>;
}

export function RunOverlayChart({
  data,
  variables,
  assayResults,
  samples,
  events,
  slotColor,
  onZoomChange,
  logMetrics,
  onMetricScaleChange,
  xDomains,
}: RunOverlayChartProps) {
  const headingIdBase = useId();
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
        `assay:${descriptorIdentity(result.descriptor)}`,
        metricNameWithoutUnit(result.metric_display_name, result.descriptor.unit_symbol)
      );
  }
  const panels = buildRunMetricPanels({ ...data, variables: [...variables] }, codes, assays, 1000);
  const groups = runPanelGroups(panels);
  return (
    <div className="space-y-4" data-testid="run-overlay-chart">
      {groups.map((group, groupIndex) => {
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
        const groupVariables = variables.filter(
          (variable) => seriesCoordinateKey(variable.descriptor) === group.key
        );
        const groupAssays = assayResults.filter(
          (result) =>
            result.descriptor &&
            seriesCoordinateKey(result.descriptor) === group.key &&
            selected.has(`assay:${descriptorIdentity(result.descriptor)}`)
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
        const groupOverlay =
          groupAssays.length > 0 ? { results: groupAssays, samples } : undefined;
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
              {axes.map((axis, index) => (
                <div key={index} className="flex items-center gap-1.5 text-xs">
                  <span
                    aria-hidden="true"
                    className="h-[3px] w-3 rounded-sm"
                    style={{
                      backgroundColor: slotColor(
                        axis[0].code.startsWith('assay:')
                          ? groupVariables.length +
                              assays.series
                                .filter(
                                  (series) => seriesCoordinateKey(series.descriptor) === group.key
                                )
                                .findIndex((series) => series.key === axis[0].code)
                          : groupVariables.findIndex(
                              (variable) => variable.series_id === axis[0].code
                            )
                      ),
                    }}
                  />
                  {[...new Set(axis.map((panel) => metricNames.get(panel.code)))].join(', ')} ·{' '}
                  {new Set(axis.map((panel) => panel.descriptor.acquisition.id)).size}{' '}
                  {new Set(axis.map((panel) => panel.descriptor.acquisition.id)).size === 1
                    ? 'acquisition'
                    : 'acquisitions'}
                  {axis[0].unit ? ` · ${formatUnitSymbol(axis[0].unit)}` : ''} ·{' '}
                  {index === 0 ? 'left' : 'right'}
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
                      className={SEGMENTED_CLASS}
                      aria-label={`${axisInfo[index].names} y axis scale`}
                      title={
                        axisInfo[index].mixed
                          ? `Log applies to every metric on this axis: ${axisInfo[index].names}`
                          : undefined
                      }
                    >
                      <ToggleGroupItem value="linear" className={SEGMENTED_ITEM_CLASS}>
                        Linear
                      </ToggleGroupItem>
                      <ToggleGroupItem value="log" className={SEGMENTED_ITEM_CLASS}>
                        Log
                      </ToggleGroupItem>
                    </ToggleGroup>
                  )}
                </div>
              ))}
            </header>
            <RunTimeSeriesChart
              data={plottedData}
              layout={layout}
              assayResults={groupAssays}
              samples={samples}
              events={seriesCanUseRunAnnotations(group.descriptor) ? events : []}
              onZoomChange={groups.length === 1 ? onZoomChange : undefined}
              axisScales={axisScales}
              showLegend={false}
              xDomain={xDomains?.get(group.key)}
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
