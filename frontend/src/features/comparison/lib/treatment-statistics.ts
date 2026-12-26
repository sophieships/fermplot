import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import {
  comparisonFormatter,
  formatColumnValue,
  formatMeasurementValue,
  intervalComparisons,
} from '@/lib/format-measurement';

const spreads = { sd: 'SD', ci: '95% CI', range: 'Range' } as const;
export type TreatmentSpread = keyof typeof spreads;
export const treatmentSpreadOptions = Object.entries(spreads);

export function parseTreatmentSpread(value: string | undefined): TreatmentSpread {
  return value === 'ci' || value === 'range' ? value : 'sd';
}

export type TreatmentGrid = NonNullable<RunComparisonResponse['treatment_grids']>[number];
export type TreatmentLine = NonNullable<RunComparisonResponse['treatment_series']>[number];
export type TreatmentStatistics = NonNullable<
  RunComparisonResponse['treatment_summaries']
>[number]['last'];
export type TreatmentQuantiles = RunComparisonResponse['t_quantiles'];

export interface TreatmentPanelData {
  grid: TreatmentGrid;
  lines: readonly TreatmentLine[];
  labels: ReadonlyMap<string, string>;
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

/** A treatment's mean and the spread beside it, printed so the mean reads inside its interval. */
export function treatmentText(
  { n, mean, sd, min, max }: TreatmentStatistics,
  spread: TreatmentSpread,
  quantiles: TreatmentQuantiles,
  ordinaryMean = formatTreatmentValue
): { mean: string; note: string | null } {
  if (mean === null || n < 2) return { mean: ordinaryMean(mean), note: null };
  if (spread === 'sd') {
    return {
      mean: ordinaryMean(mean),
      note: sd === null ? null : `± ${formatTreatmentValue(sd)} · mean ± 1 SD`,
    };
  }
  const range = min === null || max === null ? null : { low: min, high: max };
  const interval =
    spread === 'ci' ? treatmentConfidenceInterval({ n, mean, sd, min, max }, quantiles) : range;
  if (!interval) return { mean: ordinaryMean(mean), note: null };
  const { low, high } = interval;
  // Averaging equal readings can land a rounding error outside them.
  const center = Math.min(Math.max(mean, low), high);
  const format = comparisonFormatter(intervalComparisons(center, [low, high]), (value) =>
    value === center ? ordinaryMean(value) : formatTreatmentValue(value)
  );
  const label = spread === 'ci' ? '95% CI' : 'range';
  return { mean: format(center), note: `${format(low)} to ${format(high)} · ${label}` };
}

export function treatmentPointRows({ grid, lines, labels }: TreatmentPanelData) {
  return grid.times.flatMap((time, index) =>
    lines.map((line) => ({
      time,
      treatment: labels.get(line.treatment_id)!,
      statistics: treatmentPoint(line, index),
    }))
  );
}
