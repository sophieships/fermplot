import type {
  RunComparisonResponse,
  RunComparisonWarning,
  RunComparisonWarningCode,
} from '@/lib/validation/runs.schema';
import { comparisonWarningLabel } from './comparison-empty-state';

const UUID_PATTERN = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;

/** A UUID abbreviated to its first block, for a run whose name we never loaded. */
function shortRunId(runId: string): string {
  return `${runId.slice(0, 8)}\u2026`;
}

/**
 * Rewrite the run UUIDs the backend embeds in its prose to the names the run
 * chips show right above the message (#536).
 *
 * The substitution is textual because the id appears inside a sentence the
 * backend composed; `detail.run_id` names only one of the runs a message can
 * mention. An id we hold no name for shortens to its first block rather than
 * spilling 36 characters into the sentence.
 */
export function withRunNames(text: string, runNames?: ReadonlyMap<string, string>): string {
  return text.replace(UUID_PATTERN, (runId) => {
    const name = runNames?.get(runId) ?? runNames?.get(runId.toLowerCase());
    return name ?? shortRunId(runId);
  });
}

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

function detailNumber(warning: RunComparisonWarning, key: string): number | null {
  const value = warning.detail?.[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** Sum one numeric detail across a group, null unless every warning carries it. */
function detailTotal(warnings: RunComparisonWarning[], key: string): number | null {
  let total = 0;
  for (const warning of warnings) {
    const value = detailNumber(warning, key);
    if (value === null) return null;
    total += value;
  }
  return total;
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
    const kept = detailTotal(warnings, 'point_count');
    const original = detailTotal(warnings, 'original_point_count');
    // The points actually dropped, not the budget: the budget is per series, so
    // "to 1000 points" understated a 69-series comparison by two orders of
    // magnitude (#563). A server that sends no counts keeps the old phrasing.
    return kept !== null && original !== null
      ? `${count} series downsampled, keeping ${kept.toLocaleString()} of ${original.toLocaleString()} points`
      : `${count} series downsampled to ${maxPointsPerSeries} points`;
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
  comparison: RunComparisonResponse,
  runNames?: ReadonlyMap<string, string>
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
        ? withRunNames(warnings[0].message, runNames)
        : groupSummary(code, warnings, maxPointsPerSeries),
    details:
      warnings.length === 1
        ? []
        : warnings.map((warning) => withRunNames(warning.message, runNames)),
  }));
}
