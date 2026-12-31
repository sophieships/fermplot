import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import {
  comparisonFormatter,
  formatColumnValue,
  formatMeasurementValue,
  orderComparisons,
} from '@/lib/format-measurement';
import { treatmentExclusions } from '@/lib/treatment-exclusions';

const spreads = { sd: 'SD', ci: '95% CI', range: 'Range' } as const;
export type TreatmentSpread = keyof typeof spreads;
export const treatmentSpreadOptions = Object.entries(spreads);
export const treatmentBandLabels = {
  sd: 'Run mean ± 1 SD',
  ci: 'Run mean · 95% CI across runs',
  range: 'Run mean · Range of runs',
};

export function parseTreatmentSpread(value: string | undefined): TreatmentSpread {
  return value === 'ci' || value === 'range' ? value : 'sd';
}

export type TreatmentGrid = NonNullable<RunComparisonResponse['treatment_grids']>[number];
export type TreatmentLine = NonNullable<RunComparisonResponse['treatment_series']>[number];
export type TreatmentStatistics = NonNullable<
  RunComparisonResponse['treatment_summaries']
>[number]['last'];
export type TreatmentQuantiles = RunComparisonResponse['t_quantiles'];

/** The fields the treatment charts and table read, which a saved comparison also holds. */
export type TreatmentComparison = Pick<
  RunComparisonResponse,
  | 'alignment'
  | 'assay_series'
  | 'at_time_results'
  | 'event_alignment'
  | 'metrics'
  | 'missing_series'
  | 'series'
  | 't_quantiles'
  | 'treatment_grids'
  | 'treatment_series'
  | 'treatment_summaries'
  | 'treatments'
> & { runs: readonly { id: string; name: string }[] };

export interface TreatmentPanelData {
  grid: TreatmentGrid;
  lines: readonly TreatmentLine[];
  labels: ReadonlyMap<string, string>;
  runNames: ReadonlyMap<string, string>;
  quantiles: TreatmentQuantiles;
}

export function treatmentPoint(line: TreatmentLine, index: number): TreatmentStatistics {
  return {
    n: line.n[index],
    mean: line.mean[index],
    sd: line.sd[index],
    min: line.min[index],
    max: line.max[index],
  };
}

export function treatmentConfidenceInterval(
  { n, mean, sd }: TreatmentStatistics,
  quantiles: TreatmentQuantiles
) {
  const quantile = quantiles?.[n];
  if (n < 2 || mean === null || sd === null || quantile === undefined) return null;
  const margin = quantile * (sd / Math.sqrt(n));
  const low = mean - margin;
  const high = mean + margin;
  return Number.isFinite(low) && Number.isFinite(high) ? { low, high } : null;
}

function formatTreatmentValue(value: number | null | undefined) {
  return value && Math.abs(value) < 0.01
    ? formatMeasurementValue(value)
    : formatColumnValue(value, 2);
}

function treatmentBounds(
  stats: TreatmentStatistics,
  spread: TreatmentSpread,
  quantiles: TreatmentQuantiles
) {
  const { n, mean, sd, min, max } = stats;
  if (mean === null || n < 2) return null;
  if (spread === 'ci') return treatmentConfidenceInterval(stats, quantiles);
  if (spread === 'range') return min === null || max === null ? null : { low: min, high: max };
  if (sd === null) return null;
  const low = mean - sd;
  const high = mean + sd;
  return Number.isFinite(low) && Number.isFinite(high) ? { low, high } : null;
}

/** Keep the printed mean inside the same interval the chart draws. */
export function treatmentText(
  statistics: TreatmentStatistics,
  spread: TreatmentSpread,
  quantiles: TreatmentQuantiles,
  ordinaryMean = formatTreatmentValue
) {
  const { mean, sd } = statistics;
  const bounds = treatmentBounds(statistics, spread, quantiles);
  if (mean === null || !bounds) return { mean: ordinaryMean(mean), note: null, bounds: null };
  if (spread === 'sd') {
    return {
      mean: ordinaryMean(mean),
      note: `± ${formatTreatmentValue(sd)} · mean ± 1 SD`,
      bounds,
    };
  }
  const { low, high } = bounds;
  // Averaging equal readings can land a rounding error outside them.
  const center = Math.min(Math.max(mean, low), high);
  const format = comparisonFormatter(orderComparisons([center, low, high]), (value) =>
    value === center ? ordinaryMean(value) : formatTreatmentValue(value)
  );
  const label = spread === 'ci' ? '95% CI' : 'range';
  return { mean: format(center), note: `${format(low)} to ${format(high)} · ${label}`, bounds };
}

/** `seriesCount` runs have a series here; one that `n` leaves out has no value at that time. */
export function treatmentPointRows({ grid, lines, labels, runNames }: TreatmentPanelData) {
  const treatments = lines.map((line) => ({
    line,
    treatment: labels.get(line.treatment_id)!,
    seriesCount: line.run_ids.length,
    exclusions: treatmentExclusions(line.excluded_runs, runNames),
  }));
  return grid.times.flatMap((time, index) =>
    treatments.map(({ line, ...entry }) => ({
      ...entry,
      time,
      statistics: treatmentPoint(line, index),
    }))
  );
}
