import type {
  MetricPanelAssayPoint,
  MetricPanelPhaseBand,
} from '@/components/charts/metric-panel-option';
import { formatUnitSymbol } from '@/lib/units';
import type { MeasurementCategory } from '@/lib/validation/metrics.schema';
import type {
  ProcessPhase,
  RunDataResponse,
  RunDataVariable,
} from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { metricNameWithoutUnit, type PlottableMetric } from './plottable-metrics';

/**
 * The pure part of the Data tab: what the run delivered, turned into what a panel needs.
 *
 * Separated from the component so the arithmetic — which point is under the cursor, what
 * the footnote may honestly claim, which metrics an overlay leaves behind — is testable
 * without a chart or a stylesheet.
 */

/** The part of a reference entry a panel cares about. */
export interface MetricCategoryEntry {
  code: string;
  measurement_category?: MeasurementCategory | null;
}

/** Every metric this run carries, enriched with the reference's category where known. */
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

/**
 * The x span every panel shares.
 *
 * `unified_time` when the server sent one — it is the union of the variables' times and
 * therefore already the widest honest span — and otherwise the extent of the variables
 * themselves. Null when the run has no plottable point at all.
 */
export function sharedXDomain(data: RunDataResponse): [number, number] | null {
  const times =
    data.unified_time.length > 0
      ? data.unified_time
      : data.variables.flatMap((variable) => variable.times);
  if (times.length === 0) return null;
  return [Math.min(...times), Math.max(...times)];
}

/**
 * Offline results keyed by the metric they belong to.
 *
 * A result is only plottable when its sample carries an elapsed time: a sample timed by
 * wall clock alone cannot be placed on an elapsed-hours axis without the run's own start,
 * and guessing one would put the marker at the wrong point of the curve.
 */
export function assayPointsByMetric(
  results: readonly AssayResultRead[],
  samples: readonly SampleRead[]
): Map<string, MetricPanelAssayPoint[]> {
  const hoursBySampleId = new Map<string, number>();
  for (const sample of samples) {
    if (sample.sample_time_hours != null) hoursBySampleId.set(sample.id, sample.sample_time_hours);
  }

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

/** `[hours, value]` pairs for a variable, in the order the server sent them. */
export function variablePoints(variable: RunDataVariable): [number, number | null][] {
  return variable.times.map((time, index) => [time, variable.values[index] ?? null]);
}

/**
 * What the panel may honestly say about its own completeness.
 *
 * Three sentences, because there are three cases and they are not the same claim:
 * a decimated curve (the server says so, and says the extrema survived), an intact curve,
 * and an offline metric that was never a curve.
 */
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

/** Elapsed hours as the grid's footnote states them: `0–312 h`. */
export function formatHourRange([from, to]: readonly [number, number]): string {
  return `${Math.round(from)}–${Math.round(to)} h`;
}

/**
 * The value a series carries at `hours`, for the hover card.
 *
 * Nearest sample rather than an interpolation: rule 1 forbids inventing readings between
 * the ones the instrument recorded, and a hover card is exactly where a made-up number
 * would be believed. Null when the nearest sample is itself a gap.
 */
export function valueAtHours(
  points: readonly [number, number | null][],
  hours: number
): number | null {
  if (points.length === 0) return null;
  let best = points[0];
  let bestDistance = Math.abs(points[0][0] - hours);
  for (const point of points) {
    const distance = Math.abs(point[0] - hours);
    if (distance < bestDistance) {
      best = point;
      bestDistance = distance;
    }
  }
  return best[1];
}

export interface OverlayAxisGroup {
  /** The variables on the left axis and, when there is one, the right. */
  axes: RunDataVariable[][];
  /** Everything the one axis group could not take, which the footnote has to name. */
  leftBehind: RunDataVariable[];
}

/**
 * Overlay's one axis group: at most two units, at most two axes.
 *
 * Overlay is the exception on this page. Its whole value is that two curves can be read
 * against each other, and that stops being true the moment a third scale is stacked into
 * the right-hand gutter — which is what the single chart this grid replaced did with four.
 * So the group is the first two units in plot order, and the rest is named, not squeezed.
 */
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

const MS_PER_HOUR = 3_600_000;

/** The phase the design bands. Batch is the run's ordinary state and stays `--card`. */
export const BANDED_PHASE_TYPE = 'production';

/** A phase boundary in elapsed hours, from whichever anchor the phase carries. */
function phaseHours(
  hours: number | null | undefined,
  timestamp: string | null | undefined,
  runStartMs: number | null
): number | null {
  if (hours != null && Number.isFinite(hours)) return hours;
  if (!timestamp || runStartMs === null) return null;
  const at = Date.parse(timestamp);
  return Number.isFinite(at) ? (at - runStartMs) / MS_PER_HOUR : null;
}

/**
 * The production window as a band, or null when the run does not declare one.
 *
 * Production only, and one band: the design spends the page's whole remaining orange
 * budget here, and shading the batch phase as well would tint the entire plot. A phase
 * anchored only by wall clock is converted against the run's own start, and dropped when
 * there is no start to convert against — a band at a guessed origin is worse than none.
 */
export function productionBand(
  phases: readonly ProcessPhase[] | undefined,
  runStartMs: number | null
): MetricPanelPhaseBand | null {
  const phase = phases?.find((entry) => entry.phase_type === BANDED_PHASE_TYPE);
  if (!phase) return null;
  const from = phaseHours(phase.start_time_hours, phase.start_ts_utc, runStartMs);
  const to = phaseHours(phase.end_time_hours, phase.end_ts_utc, runStartMs);
  if (from === null || to === null || to <= from) return null;
  return { from, to };
}
