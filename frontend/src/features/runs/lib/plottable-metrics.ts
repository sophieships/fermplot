import { formatUnitSymbol } from '@/lib/units';
import type { MeasurementCategory } from '@/lib/validation/metrics.schema';

/**
 * One metric a run can put on a panel.
 *
 * Identity is the metric code (`docs/contracts/metric-identity.md`), which is what the run
 * data response calls `variable_name` and what a preset is written in.
 */
export interface PlottableMetric {
  code: string;
  name: string;
  unit: string | null;
  /**
   * How the number was obtained, from the metrics reference — the only grouping the
   * reference actually exposes. Null for a metric the catalog read did not cover.
   */
  category: MeasurementCategory | null;
}

/**
 * Group headings in the picker.
 *
 * `measurement_category` and not a process family: the reference has no family field, and
 * inventing one here would make the picker's headings disagree with the metrics page and
 * with every mapping screen. It is also the more useful split for the question the picker
 * answers — an offline assay is a handful of points and a process variable is a curve.
 */
export const METRIC_CATEGORY_LABEL: Record<MeasurementCategory, string> = {
  process_variable: 'Process variables',
  offline_assay: 'Offline assays',
  calculated: 'Calculated',
  derived: 'Derived',
};

/** Where a metric the catalog read did not cover is listed. */
export const UNCATEGORISED_LABEL = 'Other';

/** The order the picker lists the groups in: curves first, then points, then arithmetic. */
const CATEGORY_ORDER: (MeasurementCategory | null)[] = [
  'process_variable',
  'offline_assay',
  'calculated',
  'derived',
  null,
];

export interface MetricGroup {
  label: string;
  metrics: PlottableMetric[];
}

/** The picker's groups, in a fixed order, with empty ones dropped. */
export function groupMetricsByCategory(metrics: readonly PlottableMetric[]): MetricGroup[] {
  return CATEGORY_ORDER.map((category) => ({
    label: category === null ? UNCATEGORISED_LABEL : METRIC_CATEGORY_LABEL[category],
    metrics: metrics.filter((metric) => (metric.category ?? null) === category),
  })).filter((group) => group.metrics.length > 0);
}

/**
 * The metrics matching a search box.
 *
 * Name and code both, because a reader who knows the column header types the code and a
 * reader who knows the process types the words.
 */
export function filterMetrics(
  metrics: readonly PlottableMetric[],
  query: string
): PlottableMetric[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [...metrics];
  return metrics.filter(
    (metric) =>
      metric.name.toLowerCase().includes(needle) || metric.code.toLowerCase().includes(needle)
  );
}

/**
 * A metric's name with a trailing copy of its own unit removed.
 *
 * Display names are written by the ingest, not by the catalog, and many of them carry the
 * unit the column header carried: `Product Concentration (g/L)`. The panel header, the
 * chip and the table put the unit in their own mono slot beside the name, so the raw name
 * reads `Product Concentration (g/L) g/L` — one fact, twice, in two typefaces.
 *
 * Only an exact match is dropped, compared after `formatUnitSymbol` so `(C)` and `°C` are
 * the same unit. `Optical Density (600nm)` keeps its parenthesis, because `600nm` is not
 * what that metric is measured in — it is part of what the metric *is*.
 */
export function metricNameWithoutUnit(name: string, unit: string | null): string {
  const symbol = formatUnitSymbol(unit);
  if (!symbol) return name;
  const trailing = /^(.*?)\s*\(([^()]*)\)\s*$/.exec(name);
  if (!trailing) return name;
  if (formatUnitSymbol(trailing[2]) !== symbol) return name;
  // A name that is *only* its unit -- an ingest that headed the column `(g/L)` and nothing
  // else -- strips to the empty string, and an unnamed chip beside an unnamed panel is
  // worse than one fact printed twice. The raw name at least identifies the curve.
  return trailing[1] || name;
}
