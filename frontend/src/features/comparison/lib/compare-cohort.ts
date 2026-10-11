import type {
  MetricPanelAssayPoint,
  MetricPanelFlaggedPoint,
} from '@/components/charts/metric-panel-option';
import { metricNameWithoutUnit } from '@/features/runs/lib/plottable-metrics';
import { type ChartGapSpan, gapAwareSeries } from '@/lib/chart-rules';
import { countLabel, pluralize } from '@/lib/count-label';
import { numericExtent } from '@/lib/numeric-extent';
import {
  acquisitionDetailLabel,
  seriesCanUseRunAnnotations,
  seriesCoordinateKey,
  seriesCoordinateLabel,
} from '@/lib/series-identity';
import { temporalToleranceHours } from '@/lib/temporal-nearest';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';
import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/validation/runs.schema';
import type { ObservationOrigin, SeriesDescriptor } from '@/lib/validation/series.schema';
import type { UnitReconciliation } from '../hooks/use-comparison-params';
import { runSlotIsDashed } from './run-color-slots';

const MS_PER_HOUR = 3_600_000;

export interface CohortSample {
  observationOrigin: ObservationOrigin;
  timestampUtc: string | null;
  hours: number;
  value: number | null;
  quality: Quality;
  gapAfter: boolean;
}

export interface CohortRunSeries {
  seriesId: string;
  acquisitionId: string;
  descriptor: SeriesDescriptor;
  seriesName: string;
  runId: string;
  runName: string;
  slot: number;
  dashed: boolean;
  samples: CohortSample[];
  points: [number, number | null][];
  gapSpans: ChartGapSpan[];
  assayPoints: MetricPanelAssayPoint[];
  flaggedPoints: MetricPanelFlaggedPoint[];
  unit: string | null;
  pointCount: number;
  originalPointCount: number;
  downsampled: boolean;
  toleranceHours: number;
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
  canUseRunAnnotations: boolean;
  code: string;
  name: string;
  unit: string | null;
  series: CohortRunSeries[];
  excluded: CohortExclusion[];
  converted: CohortExclusion[];
  yDomain: [number, number] | null;
  offline: boolean;
}

export type CohortAxisMode = 'relative' | 'clock';

/**
 * Hours since the Unix epoch. Clock mode keeps the hours value axis and moves the origin
 * to the epoch; `panelXAxisLabel` with a zero `clockOriginMs` then prints the real date.
 */
function clockHours(timestamp: string | null | undefined): number | null {
  if (!timestamp) return null;
  const at = Date.parse(timestamp);
  return Number.isFinite(at) ? at / MS_PER_HOUR : null;
}

function seriesSamples(series: RunComparisonSeries, mode: CohortAxisMode): CohortSample[] {
  const samples: CohortSample[] = [];
  for (const [index, point] of series.points.entries()) {
    const hours = mode === 'clock' ? clockHours(point.ts_utc) : point.time_hours;
    // No timestamp: drop the point rather than plot it at hour zero; the alignment fallback counts the drops.
    if (hours === null || !Number.isFinite(hours)) continue;
    samples.push({
      observationOrigin: point.observation_origin,
      timestampUtc: point.ts_utc ?? null,
      hours,
      value: point.value,
      quality: point.quality,
      gapAfter: series.gap_after[index],
    });
  }
  return samples;
}

function flaggedSamples(samples: readonly CohortSample[]): MetricPanelFlaggedPoint[] {
  return samples.flatMap((sample) =>
    sample.value === null || !Number.isFinite(sample.value) || sample.quality === 'good'
      ? []
      : [{ hours: sample.hours, value: sample.value, quality: sample.quality }]
  );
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
  members: readonly RunComparisonSeries[],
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
    const details = indexes.map((index) => acquisitionDetailLabel(members[index].descriptor.acquisition));
    const distinct =
      details.every((detail) => detail !== null) && new Set(details).size === details.length;
    indexes.forEach((index, position) => {
      names[index] = `${runName} · ${distinct ? details[position] : `acquisition ${position + 1}`}`;
    });
  }
  return names;
}

/** A y extent expanded to whole 1/2/5 × 10ⁿ tick steps, so the shared axis gets round labels. */
export function niceExtent(extent: [number, number] | null, ticks = 3): [number, number] | null {
  if (!extent) return null;
  const [min, max] = extent;
  if (!Number.isFinite(min) || !Number.isFinite(max)) return null;
  if (min === max) {
    // A flat series has no extent; 10% either side keeps it visible.
    const pad = Math.abs(min) > 0 ? Math.abs(min) * 0.1 : 1;
    return [min - pad, max + pad];
  }
  const rough = (max - min) / ticks;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10]
    .map((factor) => factor * magnitude)
    .find((candidate) => candidate >= rough);
  if (!step || !Number.isFinite(step)) return extent;
  return [Math.floor(min / step) * step, Math.ceil(max / step) * step];
}

export interface CohortPanelInput {
  comparison: RunComparisonResponse;
  metricCodes: readonly string[];
  runIds: readonly string[];
  runSlots: ReadonlyMap<string, number>;
  runNames: ReadonlyMap<string, string>;
  units: UnitReconciliation;
  mode: CohortAxisMode;
  offlineCodes: ReadonlySet<string>;
}

export function cohortPanels(input: CohortPanelInput): CohortPanel[] {
  const { comparison, metricCodes, runIds, runSlots, runNames, units, mode } = input;
  const order = new Map(runIds.map((id, index) => [id, index]));
  return metricCodes.flatMap((code) => {
    const entries = comparison.series
      .filter((entry) => entry.variable_name === code && order.has(entry.run_id))
      .sort((left, right) => (order.get(left.run_id) ?? 0) - (order.get(right.run_id) ?? 0));
    const majorityUnit = panelUnit(entries.map((entry) => entry.unit ?? null));
    const groups = new Map<string, RunComparisonSeries[]>();
    for (const entry of entries) {
      if (units === 'strict' && !sameUnit(entry.unit ?? null, majorityUnit)) continue;
      const descriptor = entry.descriptor;
      const key = JSON.stringify([
        descriptor.metric_id,
        descriptor.metric_version,
        descriptor.unit_id,
        descriptor.unit_symbol,
        descriptor.method,
        descriptor.basis,
        descriptor.acquisition.source_kind,
        seriesCoordinateKey(descriptor),
      ]);
      groups.set(key, [...(groups.get(key) ?? []), entry]);
    }
    return [...groups.entries()].map(([key, members], index) => {
      const descriptor = members[0].descriptor;
      const unit = descriptor.unit_symbol;
      const offline = descriptor.acquisition.source_kind === 'assay';
      const names = panelSeriesNames(members, runNames);
      const series: CohortRunSeries[] = members.map((entry, position) => {
        const runName = runNames.get(entry.run_id) ?? entry.run_id;
        const samples = seriesSamples(entry, mode);
        const chart = gapAwareSeries(
          samples.map((sample) => [sample.hours, sample.value]),
          samples.map((sample) => sample.gapAfter)
        );
        const slot = runSlots.get(entry.run_id) ?? 0;
        return {
          seriesId: entry.series_id,
          acquisitionId: entry.acquisition_id,
          descriptor: entry.descriptor,
          seriesName: names[position],
          runId: entry.run_id,
          runName,
          slot,
          dashed: runSlotIsDashed(slot),
          samples,
          points: offline ? [] : chart.points,
          gapSpans: offline ? [] : chart.gapSpans,
          assayPoints: offline
            ? samples.flatMap((sample) =>
                sample.value === null
                  ? []
                  : [{ hours: sample.hours, value: sample.value, quality: sample.quality }]
              )
            : [],
          flaggedPoints: offline ? [] : flaggedSamples(samples),
          unit,
          pointCount: samples.length,
          originalPointCount: entry.original_point_count ?? entry.point_count,
          downsampled: entry.downsampled,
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
      return {
        code: index === 0 ? code : JSON.stringify([code, key]),
        metricCode: code,
        name: metricNameWithoutUnit(members[0].variable_display_name, unit),
        unit,
        coordinateKey: seriesCoordinateKey(descriptor),
        coordinateLabel: seriesCoordinateLabel(descriptor),
        canUseRunAnnotations: members.every((entry) =>
          seriesCanUseRunAnnotations(entry.descriptor)
        ),
        series,
        excluded,
        converted: [],
        offline,
        yDomain: niceExtent(
          numericExtent(
            series.flatMap((entry) =>
              entry.samples.flatMap((sample) => (sample.value === null ? [] : [sample.value]))
            )
          )
        ),
      };
    });
  });
}

export function cohortCoordinateDomain(
  panels: readonly CohortPanel[],
  coordinateKey: string
): [number, number] | null {
  return cohortXDomain(panels.filter((panel) => panel.coordinateKey === coordinateKey));
}

/** The x span every panel shares: the cohort's longest run. */
export function cohortXDomain(panels: readonly CohortPanel[]): [number, number] | null {
  const hours = panels.flatMap((panel) =>
    panel.series.flatMap((entry) => entry.samples.map((sample) => sample.hours))
  );
  return numericExtent(hours);
}

/** The per-run point sentence when every run's counts agree, a cohort-wide total otherwise. */
export function cohortPanelFootnote(panel: CohortPanel): string {
  const runs = new Set(panel.series.map((entry) => entry.runId)).size;
  const seriesCount = panel.series.length;
  if (runs === 0) return 'no runs plotted';
  if (seriesCount !== runs) {
    const points = panel.series.reduce((total, entry) => total + entry.pointCount, 0);
    const original = panel.series.reduce((total, entry) => total + entry.originalPointCount, 0);
    return `${points.toLocaleString()}${points !== original ? ` of ${original.toLocaleString()}` : ''} observations across ${seriesCount} independent series in ${countLabel(runs, 'run')}`;
  }
  if (panel.offline) {
    const points = panel.series.reduce((total, entry) => total + entry.pointCount, 0);
    return `showing ${points.toLocaleString()} assay points across ${runs.toLocaleString()} ${pluralize(runs, 'run')} · offline, no downsampling`;
  }

  const shown = panel.series.map((entry) => entry.pointCount);
  const original = panel.series.map((entry) => entry.originalPointCount);
  const decimated = panel.series.some((entry) => entry.downsampled);
  const uniform = new Set(shown).size === 1 && new Set(original).size === 1;

  if (!decimated) {
    return uniform
      ? `showing ${shown[0].toLocaleString()} points per run`
      : `showing ${shown.reduce((a, b) => a + b, 0).toLocaleString()} points across ${runs.toLocaleString()} ${pluralize(runs, 'run')}`;
  }
  return uniform
    ? `showing ${shown[0].toLocaleString()} of ${original[0].toLocaleString()} points per run · extrema preserved`
    : `showing ${shown.reduce((a, b) => a + b, 0).toLocaleString()} of ${original.reduce((a, b) => a + b, 0).toLocaleString()} points across ${runs.toLocaleString()} ${pluralize(runs, 'run')} · extrema preserved`;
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
