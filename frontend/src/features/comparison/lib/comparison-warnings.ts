import type {
  RunComparisonResponse,
  RunComparisonWarning,
  RunComparisonWarningCode,
} from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { formatCount } from '@/lib/format-number';
import type { ComparisonExclusionGroup, ComparisonExclusionReason } from './comparison-exclusions';

const UUID_PATTERN = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;

function shortRunId(runId: string): string {
  return `${runId.slice(0, 8)}\u2026`;
}

/** Replace the run UUIDs in backend prose with the names the run chips show (#536). */
export function withRunNames(text: string, runNames?: ReadonlyMap<string, string>): string {
  return text.replace(UUID_PATTERN, (runId) => {
    const name = runNames?.get(runId) ?? runNames?.get(runId.toLowerCase());
    return name ?? shortRunId(runId);
  });
}

export const COMPARISON_WARNING_LABELS: Record<RunComparisonWarningCode, string> = {
  unit_mismatch: 'Mixed units',
  basis_mismatch: 'Mixed measurement basis',
  method_mismatch: 'Mixed measurement method',
  missing_anchor: 'Event anchor not found',
  missing_phase: 'Phase not found',
  unsafe_conversion: 'Unit conversion refused',
  series_downsampled: 'Series downsampled',
  missing_absolute_timestamps: 'No absolute timestamps',
  metadata_incomplete: 'Incomplete measurement metadata',
  missing_relative_time: 'No relative time',
  import_gap: 'Readings left out during import',
  non_numeric_skipped: 'Non-numeric values skipped',
  no_curated_measurements: 'Run has no time-series measurements',
};

export function comparisonWarningLabel(code: string): string {
  return COMPARISON_WARNING_LABELS[code as RunComparisonWarningCode] ?? code;
}

/** Every warning under one code as one card: a 3-run × 23-metric comparison returns ~69 downsampling warnings (#536). */
export type ComparisonWarningGroup = {
  code: RunComparisonWarningCode;
  label: string;
  count: number;
  summary: string;
  details: string[];
};

function detailString(warning: RunComparisonWarning, key: string): string | null {
  const value = warning.detail[key];
  return typeof value === 'string' && value ? value : null;
}

function detailNumber(warning: RunComparisonWarning, key: string): number | null {
  const value = warning.detail[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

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

function groupSummary(
  code: RunComparisonWarningCode,
  warnings: RunComparisonWarning[],
  maxPointsPerSeries: number
): string {
  const count = warnings.length;
  if (code === 'series_downsampled') {
    const kept = detailTotal(warnings, 'point_count');
    const original = detailTotal(warnings, 'original_point_count');
    // Points dropped, not the budget: the budget is per series and understated a 69-series comparison (#563).
    return kept !== null && original !== null
      ? `${count} series downsampled, keeping ${formatCount(kept)} of ${formatCount(original)} points`
      : `${count} series downsampled to ${maxPointsPerSeries} points`;
  }

  const seriesCount = distinctCount(warnings, 'variable_name');
  const runCount = distinctCount(warnings, 'run_id');
  if (seriesCount > 0 && runCount > 0) {
    return `${count} warnings across ${countLabel(seriesCount, 'metric')} and ${countLabel(runCount, 'run')}`;
  }
  if (runCount > 0) {
    return `${count} warnings across ${countLabel(runCount, 'run')}`;
  }
  return `${count} warnings`;
}

type WarnedComparison = Pick<RunComparisonResponse, 'warnings'> & {
  request: Pick<RunComparisonResponse['request'], 'max_points_per_series'>;
};

/** One group per code, in first-appearance order so the backend's priority survives. */
export function groupComparisonWarnings(
  comparison: WarnedComparison,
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

/** Warnings not already stated by the footnotes (decimation) or their own sentences (exclusions, unit). */
export function comparisonDiagnostics(
  comparison: WarnedComparison,
  runNames: ReadonlyMap<string, string>,
  exclusions: readonly ComparisonExclusionGroup[]
): ComparisonWarningGroup[] {
  // By group, not by code: a run can warn without being excluded -- an anchorless run
  // whose metric has no numeric rows, or `missing_absolute_timestamps` on an absolute
  // read that keeps its points -- and nothing else on the page would report those.
  const spokenFor = new Set(exclusions.map((group) => group.reason));
  return groupComparisonWarnings(comparison, runNames).filter(
    (group) =>
      group.code !== 'series_downsampled' &&
      group.code !== 'unit_mismatch' &&
      !spokenFor.has(group.code as ComparisonExclusionReason)
  );
}
