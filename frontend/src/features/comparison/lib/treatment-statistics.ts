import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import {
  formatColumnValue,
  formatMeasurementBounds,
  formatMeasurementValue,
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

export function formatTreatmentValue(value: number | null | undefined) {
  return value && Math.abs(value) < 0.01
    ? formatMeasurementValue(value)
    : formatColumnValue(value, 2);
}

function formatTreatmentInterval(low: number, high: number) {
  const start = formatTreatmentValue(low);
  const end = formatTreatmentValue(high);
  return (low !== high && start === end ? formatMeasurementBounds(low, high) : [start, end]).join(
    ' to '
  );
}

export function treatmentSpreadText(
  statistics: TreatmentStatistics,
  spread: TreatmentSpread,
  quantiles: TreatmentQuantiles
): string | null {
  if (statistics.n < 2) return null;
  if (spread === 'sd') {
    return statistics.sd === null ? null : `± ${formatTreatmentValue(statistics.sd)} · mean ± 1 SD`;
  }
  if (spread === 'ci') {
    const interval = treatmentConfidenceInterval(statistics, quantiles);
    return interval ? `${formatTreatmentInterval(interval.low, interval.high)} · 95% CI` : null;
  }
  return statistics.min === null || statistics.max === null
    ? null
    : `${formatTreatmentInterval(statistics.min, statistics.max)} · range`;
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
