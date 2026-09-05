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
  return [...new Map(variables.map((variable) => [variable.variable_name, variable])).values()].map((variable) => ({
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

/** Why assay results are kept off their metric's axis. */
export type AssayExclusionReason =
  | 'unconvertible'
  | 'axis_unit_mismatch'
  | 'no_reported_unit';

/** One metric's assay results kept off the overlay for one unit reason. */
export interface AssayOverlayExclusion {
  metricCode: string;
  reason: AssayExclusionReason;
  count: number;
  unitSymbols: string[];
}

export interface AssayOverlay {
  pointsByMetric: Map<string, MetricPanelAssayPoint[]>;
  /** Unit reasons only; a result with no numeric value or no timed sample is not plottable
   * for reasons that have nothing to do with units. */
  excluded: AssayOverlayExclusion[];
}

/** The unit a metric's panel states on its axis, which its assay points are drawn against. */
export interface MetricAxisUnit {
  code: string;
  unit: string | null;
}

// Symbols are compared, never converted: #637 forbids converting in the client, so a point
// is drawn only on an axis that states the unit the point is in — a `1000 mg/L` result has
// to stay off a `g/L` axis rather than be drawn there as 1000, and a canonical value has to
// stay off an axis the curve labels with another unit. A metric absent from
// `axisUnitByMetric` has no panel and so no axis to disagree with.
function exclusionReason(
  result: AssayResultRead,
  axisUnitByMetric: ReadonlyMap<string, readonly (string | null)[]>
): AssayExclusionReason | null {
  if (result.canonical_status === 'unconvertible') return 'unconvertible';
  const axisUnit = axisUnitByMetric.get(result.metric_code);
  if (axisUnit === undefined) return null;
  const plottedUnit =
    result.canonical_status === 'converted'
      ? formatUnitSymbol(result.canonical_unit_symbol)
      : formatUnitSymbol(result.unit_symbol);
  if (axisUnit.includes(plottedUnit)) return null;
  return plottedUnit === null ? 'no_reported_unit' : 'axis_unit_mismatch';
}

/**
 * Group assay results onto the shared elapsed-hours axis. A result whose analyte defines a
 * canonical unit is plotted at its canonical value, and excluded when the backend could not
 * produce one (#637). An analyte that defines no canonical unit expected no conversion, so its
 * results are plotted as reported, but only on an axis stating the same unit. No conversion
 * happens here.
 */
export function assayPointsByMetric(
  results: readonly AssayResultRead[],
  samples: readonly SampleRead[],
  axisMetrics: readonly MetricAxisUnit[],
  originMs: number | null = null
): AssayOverlay {
  const hoursBySampleId = sampleElapsedHours(samples, originMs);
  const axisUnitByMetric = new Map<string, (string | null)[]>();
  for (const metric of axisMetrics) {
    const units = axisUnitByMetric.get(metric.code) ?? [];
    units.push(formatUnitSymbol(metric.unit));
    axisUnitByMetric.set(metric.code, units);
  }

  const pointsByMetric = new Map<string, MetricPanelAssayPoint[]>();
  const excludedByKey = new Map<
    string,
    { metricCode: string; reason: AssayExclusionReason; count: number; unitSymbols: Set<string> }
  >();
  for (const result of results) {
    if (result.value_numeric == null) continue;
    const hours = hoursBySampleId.get(result.sample_id);
    if (hours == null) continue;
    const reason = exclusionReason(result, axisUnitByMetric);
    if (reason !== null) {
      const key = `${result.metric_code}\u0000${reason}`;
      const entry = excludedByKey.get(key) ?? {
        metricCode: result.metric_code,
        reason,
        count: 0,
        unitSymbols: new Set<string>(),
      };
      entry.count += 1;
      if (result.unit_symbol) entry.unitSymbols.add(result.unit_symbol);
      excludedByKey.set(key, entry);
      continue;
    }
    const converted = result.canonical_status === 'converted';
    const points = pointsByMetric.get(result.metric_code) ?? [];
    points.push({
      hours,
      value: converted ? (result.canonical_value_numeric ?? result.value_numeric) : result.value_numeric,
      unit: converted ? (result.canonical_unit_symbol ?? null) : (result.unit_symbol ?? null),
      quality: result.quality,
      reported: { value: result.value_numeric, unit: result.unit_symbol ?? null },
    });
    pointsByMetric.set(result.metric_code, points);
  }
  for (const points of pointsByMetric.values()) {
    points.sort((left, right) => left.hours - right.hours);
  }
  const excluded = [...excludedByKey.values()]
    .map((entry) => ({
      metricCode: entry.metricCode,
      reason: entry.reason,
      count: entry.count,
      unitSymbols: [...entry.unitSymbols].sort(),
    }))
    .sort(
      (left, right) =>
        left.metricCode.localeCompare(right.metricCode) ||
        left.reason.localeCompare(right.reason)
    );
  return { pointsByMetric, excluded };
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
