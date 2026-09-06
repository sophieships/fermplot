import type {
  MetricPanelAssayPoint,
  MetricPanelFlaggedPoint,
} from '@/components/charts/metric-panel-option';
import { metricNameWithoutUnit } from '@/features/runs/lib/plottable-metrics';
import { numericExtent } from '@/lib/numeric-extent';
import { gapAwareSeries, type ChartGapSpan } from '@/lib/chart-rules';
import { formatUnitSymbol } from '@/lib/units';
import { temporalToleranceHours } from '@/lib/temporal-nearest';
import type { Quality } from '@/lib/validation/common.schema';
import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/validation/runs.schema';
import type { UnitReconciliation } from '../hooks/use-comparison-params';
import { runSlotIsDashed } from './run-color-slots';

const MS_PER_HOUR = 3_600_000;

export interface CohortSample {
  hours: number;
  value: number | null;
  quality: Quality;
  gapAfter: boolean;
}

export interface CohortRunSeries {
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
  const byMetric = new Map<string, RunComparisonSeries[]>();
  for (const series of comparison.series) {
    byMetric.set(series.variable_name, [...(byMetric.get(series.variable_name) ?? []), series]);
  }
  const displayNames = new Map(
    comparison.metrics.map((metric) => [metric.variable_name, metric.variable_display_name])
  );
  const runOrder = new Map(runIds.map((runId, index) => [runId, index]));

  return metricCodes.flatMap((code) => {
    const entries = (byMetric.get(code) ?? [])
      .filter((series) => runOrder.has(series.run_id))
      .sort((left, right) => (runOrder.get(left.run_id) ?? 0) - (runOrder.get(right.run_id) ?? 0));
    const majorityUnit = panelUnit(entries.map((series) => series.unit ?? null));
    const targetUnits = units === 'strict' ? [majorityUnit] : [majorityUnit, ...entries.map((entry) => entry.unit ?? null).filter((unit, index, all) => !sameUnit(unit, majorityUnit) && all.findIndex((other) => sameUnit(other, unit)) === index)];
    return targetUnits.map((unit, unitIndex) => {
    const rawName = displayNames.get(code) ?? entries[0]?.variable_display_name ?? code;

    const series: CohortRunSeries[] = [];
    const excluded: CohortExclusion[] = [];
    const converted: CohortExclusion[] = [];

    for (const entry of entries) {
      const runName = runNames.get(entry.run_id) ?? entry.run_id;
      const matches = sameUnit(entry.unit ?? null, unit);
      if (!matches) {
        excluded.push({ runId: entry.run_id, runName, unit: entry.unit ?? null });
        continue;
      }
      const slot = runSlots.get(entry.run_id) ?? 0;
      const samples = seriesSamples(entry, mode);
      const chartSeries = gapAwareSeries(
        samples.map((sample) => [sample.hours, sample.value]),
        samples.map((sample) => sample.gapAfter)
      );
      const offline = input.offlineCodes.has(code);
      series.push({
        runId: entry.run_id,
        runName,
        slot,
        dashed: runSlotIsDashed(slot),
        samples,
        points: chartSeries.points,
        gapSpans: chartSeries.gapSpans,
        assayPoints: offline
          ? samples.flatMap((sample) =>
              sample.value === null || !Number.isFinite(sample.value)
                ? []
                : [{ hours: sample.hours, value: sample.value, quality: sample.quality }]
            )
          : [],
        // Empty for an offline metric: its scatter already splits the same samples by quality.
        flaggedPoints: offline ? [] : flaggedSamples(samples),
        unit: entry.unit ?? null,
        pointCount: samples.length,
        originalPointCount: entry.original_point_count ?? entry.point_count,
        downsampled: entry.downsampled,
        toleranceHours: temporalToleranceHours({
          medianIntervalHours: entry.median_interval_hours,
          downsampled: entry.downsampled,
          hours: samples.map((sample) => sample.hours),
          maxPoints: comparison.request.max_points_per_series,
        }),
      });
    }

    const values = series.flatMap((entry) =>
      entry.samples.flatMap((sample) =>
        sample.value !== null && Number.isFinite(sample.value) ? [sample.value] : []
      )
    );

    return {
      code: unitIndex === 0 ? code : JSON.stringify([code, unit]),
      name: metricNameWithoutUnit(rawName, unit),
      unit,
      series,
      excluded,
      converted,
      // Extent over plotted runs only: an excluded run would scale the panel to a curve nobody sees.
      yDomain: niceExtent(numericExtent(values)),
      offline: input.offlineCodes.has(code),
    };
    });
  });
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
  const runs = panel.series.length;
  if (runs === 0) return 'no runs plotted';
  if (panel.offline) {
    const points = panel.series.reduce((total, entry) => total + entry.pointCount, 0);
    return `showing ${points.toLocaleString()} assay points across ${runs.toLocaleString()} runs · offline, no downsampling`;
  }

  const shown = panel.series.map((entry) => entry.pointCount);
  const original = panel.series.map((entry) => entry.originalPointCount);
  const decimated = panel.series.some((entry) => entry.downsampled);
  const uniform = new Set(shown).size === 1 && new Set(original).size === 1;

  if (!decimated) {
    return uniform
      ? `showing ${shown[0].toLocaleString()} points per run`
      : `showing ${shown.reduce((a, b) => a + b, 0).toLocaleString()} points across ${runs.toLocaleString()} runs`;
  }
  return uniform
    ? `showing ${shown[0].toLocaleString()} of ${original[0].toLocaleString()} points per run · extrema preserved`
    : `showing ${shown.reduce((a, b) => a + b, 0).toLocaleString()} of ${original.reduce((a, b) => a + b, 0).toLocaleString()} points across ${runs.toLocaleString()} runs · extrema preserved`;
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
