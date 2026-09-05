import type {
  MetricPanelAssayPoint,
  MetricPanelFlaggedPoint,
  MetricPanelPhaseBand,
} from '@/components/charts/metric-panel-option';
import { numericExtent } from '@/lib/numeric-extent';
import { gapAwareSeries, type GapAwareSeries } from '@/lib/chart-rules';
import { MS_PER_HOUR, sampleElapsedHours } from '@/lib/sample-elapsed-hours';
import { formatUnitSymbol } from '@/lib/units';
import type { MeasurementCategory } from '@/lib/validation/metrics.schema';
import type {
  ProcessPhase,
  RunDataResponse,
  RunDataVariable,
} from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { metricNameWithoutUnit, type PlottableMetric } from './plottable-metrics';

export interface MetricCategoryEntry {
  code: string;
  measurement_category?: MeasurementCategory | null;
}

export function plottableMetrics(
  variables: readonly RunDataVariable[],
  catalog: readonly MetricCategoryEntry[] | undefined
): PlottableMetric[] {
  const categoryByCode = new Map(
    (catalog ?? []).map((metric) => [metric.code, metric.measurement_category ?? null])
  );
  return variables.map((variable) => ({
    code: variable.variable_name,
    name: metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null),
    unit: variable.unit ?? null,
    category: categoryByCode.get(variable.variable_name) ?? null,
  }));
}

export function sharedXDomain(data: RunDataResponse): [number, number] | null {
  const times =
    data.unified_time.length > 0
      ? data.unified_time
      : data.variables.flatMap((variable) => variable.times);
  return numericExtent(times);
}

export function assayPointsByMetric(
  results: readonly AssayResultRead[],
  samples: readonly SampleRead[],
  originMs: number | null = null
): Map<string, MetricPanelAssayPoint[]> {
  const hoursBySampleId = sampleElapsedHours(samples, originMs);

  const byMetric = new Map<string, MetricPanelAssayPoint[]>();
  for (const result of results) {
    if (result.value_numeric == null) continue;
    const hours = hoursBySampleId.get(result.sample_id);
    if (hours == null) continue;
    const points = byMetric.get(result.metric_code) ?? [];
    points.push({ hours, value: result.value_numeric, quality: result.quality });
    byMetric.set(result.metric_code, points);
  }
  for (const points of byMetric.values()) points.sort((left, right) => left.hours - right.hours);
  return byMetric;
}

export function variablePoints(variable: RunDataVariable): [number, number | null][] {
  return variable.times.map((time, index) => [time, variable.values[index] ?? null]);
}

/** Plottable points whose stored quality is not `good`, each carrying that quality. */
export function variableFlaggedPoints(variable: RunDataVariable): MetricPanelFlaggedPoint[] {
  const flagged: MetricPanelFlaggedPoint[] = [];
  variable.times.forEach((hours, index) => {
    const value = variable.values[index];
    const quality = variable.qualities[index];
    if (value != null && quality !== 'good') flagged.push({ hours, value, quality });
  });
  return flagged;
}

export function variableChartSeries(variable: RunDataVariable): GapAwareSeries {
  return gapAwareSeries(variablePoints(variable), variable.gap_after);
}

export function panelFootnote(
  variable: RunDataVariable | undefined,
  assayCount: number
): string {
  if (!variable || variable.times.length === 0) {
    return `showing ${assayCount.toLocaleString()} assay points · offline, no downsampling`;
  }
  const shown = variable.times.length;
  if (variable.downsampled) {
    const original = variable.original_point_count ?? shown;
    return `showing ${shown.toLocaleString()} of ${original.toLocaleString()} points · extrema preserved`;
  }
  return `showing ${shown.toLocaleString()} points`;
}

export function formatHourRange([from, to]: readonly [number, number]): string {
  return `${Math.round(from)}–${Math.round(to)} h`;
}

export interface OverlayAxisGroup {
  axes: RunDataVariable[][];
  leftBehind: RunDataVariable[];
}

export function overlayAxisGroup(variables: readonly RunDataVariable[]): OverlayAxisGroup {
  const byUnit = new Map<string, RunDataVariable[]>();
  for (const variable of variables) {
    const key = formatUnitSymbol(variable.unit) ?? '';
    byUnit.set(key, [...(byUnit.get(key) ?? []), variable]);
  }
  const units = [...byUnit.keys()].slice(0, 2);
  const axes = units.map((unit) => byUnit.get(unit) ?? []);
  const taken = new Set(axes.flat());
  return { axes, leftBehind: variables.filter((variable) => !taken.has(variable)) };
}

export const BANDED_PHASE_TYPE = 'production';

function phaseHours(
  hours: number | null | undefined,
  timestamp: string | null | undefined,
  originMs: number | null
): number | null {
  if (hours != null && Number.isFinite(hours)) return hours;
  if (!timestamp || originMs === null) return null;
  const at = Date.parse(timestamp);
  return Number.isFinite(at) ? (at - originMs) / MS_PER_HOUR : null;
}

// A phase anchored only by wall clock is converted against the run's origin and dropped when
// there is none.
export function productionBand(
  phases: readonly ProcessPhase[] | undefined,
  originMs: number | null
): MetricPanelPhaseBand | null {
  const phase = phases?.find((entry) => entry.phase_type === BANDED_PHASE_TYPE);
  if (!phase) return null;
  const from = phaseHours(phase.start_time_hours, phase.start_ts_utc, originMs);
  const to = phaseHours(phase.end_time_hours, phase.end_ts_utc, originMs);
  if (from === null || to === null || to <= from) return null;
  return { from, to };
}
