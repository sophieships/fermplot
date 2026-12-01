import type {
  RunComparisonResponse,
  RunComparisonWarning,
  RunComparisonWarningCode,
} from '@/lib/api/endpoints/runs';
import type { RunComparisonAlignmentMode } from '@/lib/validation/runs.schema';
import { comparisonPlottedPointCount } from './comparison-chart-options';
import { comparisonWarningLabel, withRunNames } from './comparison-warnings';

/** Warning codes that mean points were dropped, mapped to the hint shown for each. */
const FILTER_HINTS: Partial<Record<RunComparisonWarningCode, string>> = {
  missing_anchor: 'Switch the alignment to Elapsed time.',
  missing_phase: 'Define that phase on these runs.',
  missing_absolute_timestamps:
    'These points carry no absolute timestamp. Declaring an origin on the run persists ' +
    'one for its relative-frame rows.',
  missing_relative_time: 'Switch the alignment to Clock time.',
  metadata_incomplete: 'These points are missing the metric metadata a comparison needs.',
  non_numeric_skipped: 'The source values behind these points are not numeric.',
  unit_mismatch: 'No unit is reported by every run.',
  unsafe_conversion: 'The unit conversion was refused.',
};

const POINT_DROPPING_CODES = Object.keys(FILTER_HINTS) as RunComparisonWarningCode[];

export type ComparisonEmptyCause = {
  code: RunComparisonWarningCode;
  label: string;
  runName: string | null;
  message: string;
  hint: string | null;
};

export type ComparisonEmptyState = {
  /**
   * `no-data`: some or all runs have no measurements and nothing was dropped. `filtered`: a
   * warning reports dropped points. `no-match`: neither applies.
   */
  kind: 'no-data' | 'filtered' | 'no-match';
  title: string;
  description?: string;
  causes: ComparisonEmptyCause[];
  /** True when the alignment dropped the points and elapsed time from each run's start would keep them. */
  offerElapsed: boolean;
};

function filterHint(code: RunComparisonWarningCode, alignment: RunComparisonAlignmentMode) {
  // An absolute read plots timestamps, where the anchor rewrites nothing and so drops nothing:
  // clearing it would bring no point back (`docs/contracts/run-comparison.md`).
  if (code === 'missing_anchor' && alignment === 'absolute') return null;
  return FILTER_HINTS[code] ?? null;
}

function toCause(
  warning: RunComparisonWarning,
  runNames: Map<string, string> | undefined,
  alignment: RunComparisonAlignmentMode
): ComparisonEmptyCause {
  const runId = typeof warning.detail.run_id === 'string' ? warning.detail.run_id : null;
  return {
    code: warning.code,
    label: comparisonWarningLabel(warning.code),
    runName: runId ? (runNames?.get(runId) ?? runId) : null,
    message: withRunNames(warning.message, runNames),
    hint: filterHint(warning.code, alignment),
  };
}

/** Why the chart is empty, or null when there is something to plot. */
export function comparisonEmptyState(
  comparison: RunComparisonResponse,
  runNames?: Map<string, string>
): ComparisonEmptyState | null {
  if (comparisonPlottedPointCount(comparison) > 0) return null;

  const alignment = comparison.alignment.mode;

  const emptyRunWarnings = comparison.warnings.filter(
    (warning) => warning.code === 'no_curated_measurements'
  );
  const droppingWarnings = comparison.warnings.filter((warning) =>
    POINT_DROPPING_CODES.includes(warning.code)
  );

  if (emptyRunWarnings.length > 0 && droppingWarnings.length === 0) {
    const everyRun = emptyRunWarnings.length >= comparison.runs.length;
    return {
      kind: 'no-data',
      title: everyRun
        ? 'These runs have no measurements yet'
        : 'Some of these runs have no measurements yet',
      causes: emptyRunWarnings.map((warning) => toCause(warning, runNames, alignment)),
      offerElapsed: false,
    };
  }

  if (droppingWarnings.length > 0) {
    return {
      kind: 'filtered',
      title: 'Every point was dropped by the current view',
      causes: droppingWarnings.map((warning) => toCause(warning, runNames, alignment)),
      offerElapsed: droppingWarnings.some(
        (warning) =>
          warning.code ===
          (alignment === 'absolute' ? 'missing_absolute_timestamps' : 'missing_anchor')
      ),
    };
  }

  return {
    kind: 'no-match',
    title: 'Nothing to plot for this selection',
    description:
      comparison.metrics.length === 0
        ? 'These runs returned no numeric metrics.'
        : 'Points curation marked invalid are never plotted. Try a different metric.',
    causes: emptyRunWarnings.map((warning) => toCause(warning, runNames, alignment)),
    offerElapsed: false,
  };
}
