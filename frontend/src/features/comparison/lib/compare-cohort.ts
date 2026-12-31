import type { MetricHoverRow } from '@/components/charts/metric-hover-card';
import type {
  MetricPanelAssayPoint,
  MetricPanelFlaggedPoint,
} from '@/components/charts/metric-panel-option';
import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/api/endpoints/runs';
import { type ChartGapSpan, gapAwareSeries } from '@/lib/chart-rules';
import { formatCount } from '@/lib/format-number';
import { numericExtent } from '@/lib/numeric-extent';
import type { RunStyle } from '@/lib/run-styles';
import {
  acquisitionDetailLabel,
  frameAxisName,
  type SeriesDescriptor,
  seriesCanUseRunAnnotations,
  seriesCoordinateKey,
  seriesCoordinateLabel,
  withSuffix,
} from '@/lib/series-identity';
import { nearestTemporalObservation, temporalToleranceHours } from '@/lib/temporal-nearest';
import { comparisonRunNames } from '@/lib/treatment-exclusions';
import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import type { UnitReconciliation } from '../hooks/use-comparison-params';

import {
  type CohortSample,
  cohortSampleLabel,
  comparisonPlotSeries,
  comparisonSeriesSamples,
} from './compare-assay-series';
import type { TreatmentPanelData } from './treatment-statistics';

type CohortPanelSample = Omit<CohortSample, 'observationOrigin' | 'quality'> &
  Partial<Pick<CohortSample, 'observationOrigin' | 'quality'>> & {
    pointNote?: string;
    valueText?: string;
  };

export interface CohortRunSeries {
  seriesId: string;
  acquisitionId?: string;
  descriptor?: SeriesDescriptor;
  seriesName: string;
  runId: string;
  runName: string;
  slot: number;
  dash: number;
  condition: string | null;
  samples: CohortPanelSample[];
  points: [number, number | null][];
  gapSpans: ChartGapSpan[];
  assayPoints: MetricPanelAssayPoint[];
  flaggedPoints: MetricPanelFlaggedPoint[];
  unit: string | null;
  pointCount: number;
  originalPointCount: number;
  downsampled: boolean;
  summary: RunComparisonSeries['summary'];
  toleranceHours: number;
  treatment?: {
    band: [hours: number, low: number | null, high: number | null][];
    members: {
      id: string;
      name: string;
      points: [number, number | null][];
      flaggedPoints: MetricPanelFlaggedPoint[];
    }[];
  };
}

export interface CohortExclusion {
  runId: string;
  runName: string;
  unit: string | null;
}

export interface CohortPanel {
  metricCode: string;
  coordinateKey: string;
  coordinateLabel: string;
  alignmentOrigin?: number;
  anchorLabel?: string;
  canUseRunAnnotations: boolean;
  code: string;
  name: string;
  /** `name` before the method and basis that tell a treatment chart apart. */
  metricName?: string;
  unit: string | null;
  series: CohortRunSeries[];
  excluded: CohortExclusion[];
  converted: CohortExclusion[];
  yDomain: [number, number] | null;
  offline: boolean;
  treatment?: TreatmentPanelData;
  missingTreatments?: (Pick<CohortRunSeries, 'seriesId' | 'seriesName' | 'slot' | 'dash'> & {
    total: number;
  })[];
}

type CohortPlotSeries = Pick<
  CohortRunSeries,
  | 'seriesId'
  | 'seriesName'
  | 'runId'
  | 'slot'
  | 'dash'
  | 'condition'
  | 'points'
  | 'gapSpans'
  | 'assayPoints'
  | 'flaggedPoints'
  | 'toleranceHours'
  | 'treatment'
> & {
  descriptor?: SeriesDescriptor;
  samples: readonly Pick<
    CohortPanelSample,
    'hours' | 'value' | 'valueText' | 'sampleCode' | 'sampleName' | 'quality' | 'pointNote'
  >[];
};

export type CohortPlot = Pick<
  CohortPanel,
  | 'code'
  | 'name'
  | 'metricName'
  | 'unit'
  | 'coordinateKey'
  | 'coordinateLabel'
  | 'alignmentOrigin'
  | 'anchorLabel'
  | 'canUseRunAnnotations'
  | 'offline'
  | 'missingTreatments'
  | 'yDomain'
> & { series: readonly CohortPlotSeries[] };

export type CohortAxisMode = 'relative' | 'clock';

export function cohortLine(samples: readonly CohortSample[]) {
  const flaggedPoints = samples.flatMap((sample) =>
    sample.value === null || !Number.isFinite(sample.value) || sample.quality === 'good'
      ? []
      : [{ hours: sample.hours, value: sample.value, quality: sample.quality }]
  );
  const chart = gapAwareSeries(
    samples.map(({ hours, value }) => [hours, value]),
    samples.map(({ gapAfter }) => gapAfter)
  );
  return { ...chart, flaggedPoints };
}

/** The unit most of the cohort stores the metric in; ties go to cohort order. */
export function panelUnit(units: readonly (string | null)[]): string | null {
  const counts = new Map<string, { unit: string | null; count: number; first: number }>();
  units.forEach((unit, index) => {
    const key = formatUnitSymbol(unit) ?? '';
    const entry = counts.get(key);
    if (entry) entry.count += 1;
    else counts.set(key, { unit, count: 1, first: index });
  });
  let best: { unit: string | null; count: number; first: number } | null = null;
  for (const entry of counts.values()) {
    if (
      !best ||
      entry.count > best.count ||
      (entry.count === best.count && entry.first < best.first)
    ) {
      best = entry;
    }
  }
  return best?.unit ?? null;
}

function sameUnit(left: string | null, right: string | null): boolean {
  return (formatUnitSymbol(left) ?? '') === (formatUnitSymbol(right) ?? '');
}

/**
 * One name per series of a panel, in the panel's own order: the run name alone, and the
 * acquisition behind it only for a run that contributes more than one series to the panel,
 * which is the only case where two rows would otherwise read the same.
 */
export function panelSeriesNames(
  members: readonly Pick<RunComparisonSeries, 'run_id' | 'descriptor'>[],
  runNames: ReadonlyMap<string, string>
): string[] {
  const byRun = new Map<string, number[]>();
  members.forEach((entry, index) => {
    byRun.set(entry.run_id, [...(byRun.get(entry.run_id) ?? []), index]);
  });
  const names: string[] = [];
  for (const [runId, indexes] of byRun) {
    const runName = runNames.get(runId) ?? runId;
    if (indexes.length === 1) {
      names[indexes[0]] = runName;
      continue;
    }
    const details = indexes.map((index) =>
      acquisitionDetailLabel(members[index].descriptor.acquisition)
    );
    const distinct =
      details.every((detail) => detail !== null) && new Set(details).size === details.length;
    indexes.forEach((index, position) => {
      names[index] = `${runName} · ${distinct ? details[position] : `acquisition ${position + 1}`}`;
    });
  }
  return names;
}

export interface CohortPanelInput {
  comparison: RunComparisonResponse;
  metricCodes: readonly string[];
  runIds: readonly string[];
  runStyles: ReadonlyMap<string, RunStyle>;
  runNames: ReadonlyMap<string, string>;
  units: UnitReconciliation;
  mode: CohortAxisMode;
}

export function cohortPanels(input: CohortPanelInput): CohortPanel[] {
  const { comparison, metricCodes, runIds, runStyles, units, mode } = input;
  const runNames = comparisonRunNames({
    runs: runIds.map((id) => ({ id, name: input.runNames.get(id) ?? id })),
  });
  const order = new Map(runIds.map((id, index) => [id, index]));
  const plotted = comparisonPlotSeries(comparison);
  const panels = metricCodes.flatMap((code) => {
    const entries = plotted
      .filter((entry) => entry.variable_name === code && order.has(entry.run_id))
      .sort((left, right) => (order.get(left.run_id) ?? 0) - (order.get(right.run_id) ?? 0));
    const majorityUnit = panelUnit(entries.map((entry) => entry.unit ?? null));
    const groups = new Map<string, typeof entries>();
    for (const entry of entries) {
      if (units === 'strict' && !sameUnit(entry.unit ?? null, majorityUnit)) continue;
      const descriptor = entry.descriptor;
      const key = JSON.stringify([
        descriptor.metric_id,
        descriptor.metric_version,
        descriptor.unit_id,
        descriptor.unit_symbol,
        descriptor.acquisition.native_origin.kind === 'manual_entry' ? null : descriptor.method,
        descriptor.basis,
        descriptor.acquisition.source_kind,
        seriesCoordinateKey(descriptor),
      ]);
      groups.set(key, [...(groups.get(key) ?? []), entry]);
    }
    const hasChannelPanel = [...groups.values()].some(
      ([entry]) => entry.descriptor.acquisition.source_kind !== 'assay'
    );
    return [...groups.entries()].map(([key, members], index) => {
      const descriptor = members[0].descriptor;
      const anchorLabel =
        descriptor.view.frame === 'anchor_relative' ? comparison.event_alignment?.label : null;
      const unit = descriptor.unit_symbol;
      const offline = descriptor.acquisition.source_kind === 'assay';
      const names = panelSeriesNames(members, runNames);
      const series: CohortRunSeries[] = members.map((entry, position) => {
        const runName = runNames.get(entry.run_id) ?? entry.run_id;
        const samples = comparisonSeriesSamples(entry, mode);
        const chart = cohortLine(samples);
        const style = runStyles.get(entry.run_id) ?? { slot: 0, dash: 0, condition: null };
        return {
          seriesId: entry.series_id,
          acquisitionId: entry.acquisition_id,
          descriptor: entry.descriptor,
          seriesName: names[position],
          runId: entry.run_id,
          runName,
          ...style,
          samples,
          points: offline ? [] : chart.points,
          gapSpans: offline ? [] : chart.gapSpans,
          assayPoints: offline
            ? samples.flatMap((sample) =>
                sample.value === null
                  ? []
                  : [
                      {
                        hours: sample.hours,
                        value: sample.value,
                        quality: sample.quality,
                        observation: cohortSampleLabel(sample),
                      },
                    ]
              )
            : [],
          flaggedPoints: offline ? [] : chart.flaggedPoints,
          unit,
          pointCount: samples.length,
          originalPointCount: entry.original_point_count,
          downsampled: entry.downsampled,
          summary: entry.summary,
          toleranceHours: temporalToleranceHours({
            medianIntervalHours: entry.median_interval_hours,
            downsampled: entry.downsampled,
            hours: samples.map((sample) => sample.hours),
            maxPoints: comparison.request.max_points_per_series,
          }),
        };
      });
      const excluded = entries
        .filter((entry) => !sameUnit(entry.unit ?? null, unit))
        .map((entry) => ({
          runId: entry.run_id,
          runName: runNames.get(entry.run_id) ?? entry.run_id,
          unit: entry.unit ?? null,
        }));
      const name = metricNameWithoutUnit(members[0].variable_display_name, unit);
      const first = members[0];
      return {
        code: index === 0 ? code : JSON.stringify([code, key]),
        metricCode: code,
        name: offline && hasChannelPanel ? withSuffix(name, 'assay') : name,
        unit,
        coordinateKey: seriesCoordinateKey(descriptor),
        coordinateLabel: anchorLabel
          ? `Hours from ${anchorLabel}`
          : seriesCoordinateLabel(
              descriptor,
              'source_display_name' in first ? first.source_display_name : undefined
            ),
        anchorLabel: anchorLabel ?? undefined,
        canUseRunAnnotations: members.every((entry) =>
          seriesCanUseRunAnnotations(entry.descriptor)
        ),
        series,
        excluded,
        converted: [],
        offline,
        yDomain: numericExtent(
          series.flatMap((entry) =>
            entry.samples.flatMap((sample) => (sample.value === null ? [] : [sample.value]))
          )
        ),
      };
    });
  });

  const keysByLabel = new Map<string, string | null>();
  for (const { coordinateLabel, coordinateKey } of panels) {
    const key = keysByLabel.get(coordinateLabel);
    keysByLabel.set(
      coordinateLabel,
      key === undefined || key === coordinateKey ? coordinateKey : null
    );
  }

  return panels.map((panel) => {
    const { coordinateLabel, coordinateKey } = panel;
    if (keysByLabel.get(coordinateLabel) !== null) return panel;

    const members = [...new Set(panel.series.map(({ runId }) => runId))];
    const names = members
      .slice(0, 2)
      .map((runId) => input.runNames.get(runId) ?? `Run ${runIds.indexOf(runId) + 1}`);
    if (members.length > 2) names.push(`${formatCount(members.length - 2)} more`);
    const prefix = coordinateLabel.endsWith(')')
      ? `${coordinateLabel.slice(0, -1)} · `
      : `${coordinateLabel} (`;
    const labelWithNames = `${prefix}${names.join(', ')}`;
    let label = `${labelWithNames})`;
    for (
      let clock = 2;
      keysByLabel.has(label) && keysByLabel.get(label) !== coordinateKey;
      clock++
    ) {
      label = `${labelWithNames} · clock ${clock})`;
    }
    keysByLabel.set(label, coordinateKey);
    return { ...panel, coordinateLabel: label };
  });
}

export function cohortCoordinateDomain(
  panels: readonly CohortPanel[],
  coordinateKey: string
): [number, number] | null {
  return cohortXDomain(panels.filter((panel) => panel.coordinateKey === coordinateKey));
}

/** Treatment panels keep the shared grid's time span even when a member ends beyond its last step. */
export function cohortXDomain(panels: readonly CohortPlot[]): [number, number] | null {
  const hours = panels.flatMap((panel) => [
    ...panel.series.flatMap((entry) => entry.samples.map((sample) => sample.hours)),
    ...(panel.alignmentOrigin === undefined ? [] : [panel.alignmentOrigin]),
  ]);
  return numericExtent(hours);
}

/** The panel's hours count from an event Compare aligned the runs to, which its axis title names. */
export function cohortPanelAlignedToEvent(panel: CohortPlot | undefined): boolean {
  return (
    panel?.anchorLabel !== undefined ||
    panel?.series[0]?.descriptor?.view.frame === 'anchor_relative'
  );
}

export function cohortPanelXAxisName(panel: CohortPlot | undefined): string | undefined {
  if (panel?.anchorLabel) return `Hours from ${panel.anchorLabel}`;
  const view = panel?.series[0]?.descriptor?.view;
  return view ? frameAxisName(view.frame, view.anchor_event_type) : panel?.coordinateLabel;
}

/** How many points the chart kept when the server thinned the panel; null when every point is drawn. */
export function cohortPanelFootnote(panel: CohortPanel): string | null {
  if (!panel.series.some((entry) => entry.downsampled)) return null;
  const shown = panel.series.map((entry) => entry.pointCount);
  const original = panel.series.map((entry) => entry.originalPointCount);
  const oneSeriesPerRun =
    new Set(panel.series.map((entry) => entry.runId)).size === panel.series.length;
  if (oneSeriesPerRun && new Set(shown).size === 1 && new Set(original).size === 1) {
    return `${formatCount(shown[0])} of ${formatCount(original[0])} points per run shown`;
  }
  const total = (counts: number[]) => formatCount(counts.reduce((sum, count) => sum + count, 0));
  return `${total(shown)} of ${total(original)} points shown`;
}

export function cohortUnitNote(panel: CohortPanel, units: UnitReconciliation): string | null {
  const affected = panel.excluded;
  if (affected.length === 0) return null;
  const named = affected
    .map((entry) => `${entry.runName} reports ${formatUnitSymbol(entry.unit) ?? 'no unit'}`)
    .join(', ');
  return units === 'warn'
    ? `${affected.length} series in separate unit panels: ${named}`
    : `${affected.length} series excluded from this axis: ${named}`;
}

export function cohortHoverRows(
  panel: CohortPlot,
  cursorHours: number,
  rowName: (entry: Pick<CohortPlotSeries, 'seriesName'>) => string
): MetricHoverRow[] {
  const rows: MetricHoverRow[] = panel.series.map((entry) => {
    const match = nearestTemporalObservation(
      entry.samples,
      cursorHours,
      entry.toleranceHours,
      (sample) => sample.hours
    );
    const sample = match.observation;
    return {
      code: entry.seriesId,
      name: rowName(entry),
      unit: panel.unit,
      value: match.withinTolerance ? (sample?.value ?? null) : null,
      valueText: match.withinTolerance ? sample?.valueText : undefined,
      observationHours: match.observationHours,
      nearby: match.withinTolerance,
      slot: entry.slot,
      dash: entry.dash,
      group: entry.condition ?? undefined,
      observation: match.withinTolerance && sample ? cohortSampleLabel(sample) : undefined,
      pointNote: match.withinTolerance ? sample?.pointNote : undefined,
      quality: match.withinTolerance ? sample?.quality : undefined,
    };
  });
  for (const missing of panel.missingTreatments ?? []) {
    rows.push({
      code: missing.seriesId,
      name: rowName(missing),
      slot: missing.slot,
      dash: missing.dash,
      value: null,
      unit: panel.unit,
      observationHours: null,
      nearby: false,
      pointNote: `n = 0 of ${missing.total}`,
    });
  }
  return sortHoverRows(rows);
}

/** Grouped by condition in palette order, then highest value first; rows without one last. */
export function sortHoverRows(rows: readonly MetricHoverRow[]): MetricHoverRow[] {
  const shown = (row: MetricHoverRow) => (row.nearby ? row.value : null);
  return [...rows].sort((left, right) => {
    const group =
      (left.group === undefined ? 0 : left.slot) - (right.group === undefined ? 0 : right.slot);
    if (group !== 0) return group;
    const a = shown(left);
    const b = shown(right);
    if (a === null || b === null) return Number(a === null) - Number(b === null);
    return b - a;
  });
}
