import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { numericExtent } from '@/lib/numeric-extent';
import { assignRunStyles, type RunStyle } from '@/lib/run-styles';
import { frameAxisName, type SeriesDescriptor, withSuffix } from '@/lib/series-identity';
import { humanizeCode } from '@/lib/status';
import { comparisonRunNames } from '@/lib/treatment-exclusions';
import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import { comparisonPlotSeries, comparisonSeriesSamples } from './compare-assay-series';
import {
  type CohortPanel,
  type CohortPanelInput,
  type CohortRunSeries,
  cohortLine,
  panelSeriesNames,
  panelUnit,
} from './compare-cohort';
import { bandsInDomain } from './compare-events';
import {
  type TreatmentComparison,
  type TreatmentGrid,
  type TreatmentLine,
  type TreatmentQuantiles,
  type TreatmentSpread,
  treatmentPoint,
  treatmentText,
} from './treatment-statistics';

export interface CohortTreatment extends RunStyle {
  id: string;
  name: string;
  runIds: readonly string[];
}

export function treatmentExperimentId(comparison: RunComparisonResponse): string | undefined {
  const homeRun = comparison.treatments?.find(({ kind }) => kind !== 'reference_run')?.run_ids[0];
  return comparison.runs.find(({ id }) => id === homeRun)?.experiment_id ?? undefined;
}

export function cohortTreatments(
  comparison: Pick<TreatmentComparison, 'treatments'>
): CohortTreatment[] {
  const treatments = comparison.treatments ?? [];
  const ids = treatments.map(({ id }) => id);
  const styles = assignRunStyles(ids, new Map(ids.map((id, index) => [id, index])), new Map());
  return treatments.map(({ id, label, run_ids }) => ({
    id,
    name: label,
    runIds: run_ids,
    ...styles.get(id)!,
  }));
}

export function matchesTreatmentPanel(descriptor: SeriesDescriptor, panel: TreatmentGrid['panel']) {
  return (
    descriptor.metric_id === panel.metric_id &&
    descriptor.metric_version === panel.metric_version &&
    descriptor.unit_id === panel.unit_id &&
    descriptor.unit_symbol === panel.unit_symbol &&
    descriptor.method === panel.method &&
    descriptor.basis === panel.basis &&
    descriptor.acquisition.source_kind === panel.source_kind
  );
}

export function treatmentMembers(comparison: TreatmentComparison, { panel }: TreatmentGrid) {
  return comparisonPlotSeries(comparison).filter(
    ({ variable_name, descriptor, frame }) =>
      variable_name === panel.metric_code &&
      matchesTreatmentPanel(descriptor, panel) &&
      frame === panel.frame
  );
}

function panelMembers(comparison: TreatmentComparison, grid: TreatmentGrid) {
  const entries = treatmentMembers(comparison, grid);
  const labels = panelSeriesNames(entries, comparisonRunNames(comparison));
  return entries.map((entry, index) => {
    const { points, flaggedPoints } = cohortLine(comparisonSeriesSamples(entry, 'relative'));
    return {
      runId: entry.run_id,
      id: JSON.stringify([entry.run_id, entry.series_id]),
      name: labels[index],
      points,
      flaggedPoints,
    };
  });
}

function meanSeries(
  line: TreatmentLine,
  grid: TreatmentGrid,
  treatment: CohortTreatment,
  toleranceHours: number,
  spread: TreatmentSpread,
  quantiles: TreatmentQuantiles,
  members: ReturnType<typeof panelMembers>
) {
  const { id, name, slot, dash, condition } = treatment;
  const band: NonNullable<CohortRunSeries['treatment']>['band'] = [];
  const samples = grid.times.map((hours, index) => {
    const statistics = treatmentPoint(line, index);
    const value = statistics.mean;
    const text = treatmentText(statistics, spread, quantiles, formatMeasurementValue);
    band.push([hours, text.bounds?.low ?? null, text.bounds?.high ?? null]);
    return {
      hours,
      timeHours: hours,
      value,
      valueText: text.mean,
      pointNote: `${text.note ? `${text.note}, ` : ''}n = ${statistics.n} of ${treatment.runIds.length}`,
      timestampUtc: null,
      sourceTimeHours: null,
      gapAfter: false,
    };
  });
  return {
    seriesId: JSON.stringify([grid.panel_id, id]),
    seriesName: name,
    runId: id,
    runName: name,
    slot,
    dash,
    condition,
    samples,
    treatment: { band, members: members.filter(({ runId }) => line.run_ids.includes(runId)) },
    points: samples.map(({ hours, value }) => [hours, value]),
    unit: grid.panel.unit_symbol,
    gapSpans: [],
    assayPoints: [],
    flaggedPoints: [],
    pointCount: samples.length,
    originalPointCount: samples.length,
    downsampled: false,
    summary: null,
    toleranceHours,
  } satisfies CohortRunSeries;
}

function measuredBy({ panel }: TreatmentGrid): string {
  return [panel.method, panel.basis].filter(Boolean).join(' · ');
}

function plottedUnit(grid: TreatmentGrid): string | null {
  return formatUnitSymbol(grid.panel.unit_symbol) ?? null;
}

export function treatmentPanels(
  {
    comparison,
    metricCodes,
    runIds,
    units,
  }: Pick<CohortPanelInput, 'metricCodes' | 'runIds' | 'units'> & {
    comparison: TreatmentComparison;
  },
  treatments: readonly CohortTreatment[],
  spread: TreatmentSpread = 'sd',
  showMembers = false
): CohortPanel[] {
  const grids = comparison.treatment_grids ?? [];
  const byPanel = new Map<string, TreatmentLine[]>();
  for (const line of comparison.treatment_series ?? []) {
    const lines = byPanel.get(line.panel_id) ?? [];
    lines.push(line);
    byPanel.set(line.panel_id, lines);
  }
  const plottedLines = new Map(
    [...byPanel].map(([panelId, lines]) => [
      panelId,
      lines.filter((line) => line.mean.some((value) => value !== null)),
    ])
  );
  const byTreatment = new Map(treatments.map((treatment) => [treatment.id, treatment]));
  const labels = new Map(treatments.map(({ id, name }) => [id, name]));
  const runNames = comparisonRunNames(comparison);
  const quantiles = comparison.t_quantiles;
  return metricCodes.flatMap((metricCode) => {
    const metric = comparison.metrics.find(({ variable_name }) => variable_name === metricCode);
    const matching = grids.filter(
      (grid) =>
        grid.panel.metric_code === metricCode && (plottedLines.get(grid.panel_id)?.length ?? 0) > 0
    );
    const unitsByRun = new Map<string, (string | null)[]>();
    for (const grid of matching) {
      for (const id of plottedLines.get(grid.panel_id)!.flatMap((line) => line.run_ids)) {
        const runUnits = unitsByRun.get(id) ?? [];
        runUnits.push(grid.panel.unit_symbol);
        unitsByRun.set(id, runUnits);
      }
    }
    const majority =
      formatUnitSymbol(panelUnit(runIds.flatMap((id) => unitsByRun.get(id) ?? []))) ?? null;
    const visible = matching.filter((grid) => units === 'warn' || plottedUnit(grid) === majority);
    const hasChannels = visible.some(({ panel }) => panel.source_kind === 'timeseries');
    const mixedMethods = new Set(visible.map(measuredBy)).size > 1;
    return visible.map((grid, index): CohortPanel => {
      const { frame, unit_symbol: unit, source_kind } = grid.panel;
      const anchor = frame === 'anchor_relative' ? comparison.event_alignment : null;
      const anchorKind = anchor?.event_kind;
      const anchorLabel = anchor?.label ?? (anchorKind ? humanizeCode(anchorKind) : undefined);
      const label = metricNameWithoutUnit(metric?.variable_display_name ?? metricCode, unit);
      const metricName =
        source_kind === 'assay' && hasChannels ? withSuffix(label, 'assay') : label;
      const tolerance = Math.max(
        0,
        ...grid.times.slice(1).map((time, i) => (time - grid.times[i]) / 2)
      );
      const members = showMembers ? panelMembers(comparison, grid) : [];
      const series = plottedLines
        .get(grid.panel_id)!
        .map((line) =>
          meanSeries(
            line,
            grid,
            byTreatment.get(line.treatment_id)!,
            tolerance,
            spread,
            quantiles,
            members
          )
        );
      const excluded = matching
        .filter((other) => plottedUnit(other) !== plottedUnit(grid))
        .flatMap((other) =>
          plottedLines.get(other.panel_id)!.map(({ treatment_id }) => ({
            runId: treatment_id,
            runName: byTreatment.get(treatment_id)!.name,
            unit: other.panel.unit_symbol,
          }))
        );
      return {
        code: index === 0 ? metricCode : grid.panel_id,
        metricCode,
        name: withSuffix(metricName, mixedMethods ? measuredBy(grid) : ''),
        metricName,
        unit,
        coordinateKey: frame,
        coordinateLabel: anchorLabel ? `Hours from ${anchorLabel}` : frameAxisName(frame),
        anchorLabel,
        alignmentOrigin: frame === 'anchor_relative' ? 0 : undefined,
        canUseRunAnnotations: frame === 'anchor_relative',
        series,
        missingTreatments: treatments
          .filter(({ id }) => !series.some((item) => item.runId === id))
          .map(({ id, name, slot, dash, runIds }) => ({
            seriesId: JSON.stringify([grid.panel_id, id]),
            seriesName: name,
            slot,
            dash,
            total: runIds.length,
          })),
        excluded,
        converted: [],
        yDomain: numericExtent(
          series.flatMap(({ samples, treatment }) => [
            ...samples.flatMap(({ value }) => (value === null ? [] : [value])),
            ...treatment.band.flatMap(([, low, high]) =>
              low === null || high === null ? [] : [low, high]
            ),
            ...treatment.members.flatMap(({ points }) =>
              points.flatMap(([, value]) => (value === null ? [] : [value]))
            ),
          ])
        ),
        offline: false,
        treatment: { grid, lines: byPanel.get(grid.panel_id)!, labels, runNames, quantiles },
      };
    });
  });
}

/** A grouped chart marks only the event its hours count from. */
export function treatmentEventBands(
  panels: readonly CohortPanel[],
  xDomain: readonly [number, number] | null
): MetricPanelEventBand[] {
  const label = panels.find(({ anchorLabel }) => anchorLabel !== undefined)?.anchorLabel;
  return label ? bandsInDomain([{ label, from: 0, to: 0, everyRun: true }], xDomain) : [];
}
