import type {
  RunComparisonResponse,
  RunComparisonWarning,
  RunComparisonWarningCode,
} from '@/lib/validation/runs.schema';
import { comparisonWarningLabel } from './comparison-empty-state';

/**
 * One warning card: every warning the backend emitted under a single code.
 *
 * The backend reports downsampling per series, so a three-run × 23-metric
 * comparison returns ~69 identical-shaped warnings. Rendering one banner each
 * pushed the chart far below the fold (#536), so the view renders one card per
 * code with a counted summary and the individual messages behind a disclosure.
 */
export type ComparisonWarningGroup = {
  code: RunComparisonWarningCode;
  label: string;
  /** How many warnings the backend emitted under this code. */
  count: number;
  /** The line shown on the collapsed card. */
  summary: string;
  /**
   * The individual backend messages, empty for a single warning whose message
   * is already the summary — nothing to expand.
   */
  details: string[];
};

function detailString(warning: RunComparisonWarning, key: string): string | null {
  const value = warning.detail?.[key];
  return typeof value === 'string' && value ? value : null;
}

function distinctCount(warnings: RunComparisonWarning[], key: string): number {
  const seen = new Set<string>();
  for (const warning of warnings) {
    const value = detailString(warning, key);
    if (value) seen.add(value);
  }
  return seen.size;
}

/**
 * Summarize a group in the reader's terms.
 *
 * Downsampling gets the point budget it clipped to because that is the number
 * the reader can change; the generic shapes fall back to counting whichever
 * dimension every warning in the group carries.
 */
function groupSummary(
  code: RunComparisonWarningCode,
  warnings: RunComparisonWarning[],
  maxPointsPerSeries: number
): string {
  const count = warnings.length;
  if (code === 'series_downsampled') {
    return `${count} series downsampled to ${maxPointsPerSeries} points`;
  }

  const seriesCount = distinctCount(warnings, 'variable_name');
  const runCount = distinctCount(warnings, 'run_id');
  if (seriesCount > 0 && runCount > 0) {
    return `${count} warnings across ${seriesCount} ${seriesCount === 1 ? 'metric' : 'metrics'} and ${runCount} ${runCount === 1 ? 'run' : 'runs'}`;
  }
  if (runCount > 0) {
    return `${count} warnings across ${runCount} ${runCount === 1 ? 'run' : 'runs'}`;
  }
  return `${count} warnings`;
}

/**
 * Collapse a comparison's warnings into one group per code, in the order the
 * codes first appear so the backend's own priority survives the grouping.
 */
export function groupComparisonWarnings(
  comparison: RunComparisonResponse
): ComparisonWarningGroup[] {
  const byCode = new Map<RunComparisonWarningCode, RunComparisonWarning[]>();
  for (const warning of comparison.warnings) {
    const existing = byCode.get(warning.code);
    if (existing) existing.push(warning);
    else byCode.set(warning.code, [warning]);
  }

  const maxPointsPerSeries = comparison.request.max_points_per_series;
  return [...byCode.entries()].map(([code, warnings]) => ({
    code,
    label: comparisonWarningLabel(code),
    count: warnings.length,
    summary:
      warnings.length === 1
        ? warnings[0].message
        : groupSummary(code, warnings, maxPointsPerSeries),
    details: warnings.length === 1 ? [] : warnings.map((warning) => warning.message),
  }));
}
