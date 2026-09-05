import type {
  RunComparisonAlignmentMode,
  RunComparisonResponse,
  RunComparisonWarning,
  RunComparisonWarningCode,
} from '@/lib/validation/runs.schema';
import { comparisonPlottedPointCount } from './comparison-chart-options';
import { withRunNames } from './comparison-warnings';

export const COMPARISON_WARNING_LABELS: Record<RunComparisonWarningCode, string> = {
  unit_mismatch: 'Mixed units',
  basis_mismatch: 'Mixed measurement basis',
  method_mismatch: 'Mixed measurement method',
  missing_anchor: 'Event anchor not found',
  missing_phase: 'Phase not found',
  unsafe_conversion: 'Unit conversion refused',
  legacy_metric_identity: 'Legacy metric identity',
  series_downsampled: 'Series downsampled',
  missing_absolute_timestamps: 'No absolute timestamps',
  metadata_incomplete: 'Incomplete measurement metadata',
  missing_relative_time: 'No relative time',
  non_numeric_skipped: 'Non-numeric values skipped',
  no_curated_measurements: 'Run has no measurements',
};

export function comparisonWarningLabel(code: string): string {
  return COMPARISON_WARNING_LABELS[code as RunComparisonWarningCode] ?? code;
}

/** Warning codes caused by a control the reader can change, mapped to that control. */
const FILTER_HINTS: Partial<Record<RunComparisonWarningCode, string>> = {
  missing_anchor: 'Clear the event anchor in Context, or add that event to these runs.',
  missing_phase: 'Clear the phase filter in Context, or define that phase on these runs.',
  missing_absolute_timestamps:
    'These points carry no absolute timestamp. Declaring an origin on the run persists ' +
    'one for its relative-frame rows.',
  missing_relative_time: 'Switch the alignment from Relative to Absolute time.',
  metadata_incomplete: 'These points are missing the metric metadata a comparison needs.',
  non_numeric_skipped: 'The source values behind these points are not numeric.',
  unit_mismatch: 'Clear the requested unit in Context, or choose one every run reports.',
  unsafe_conversion: 'Clear the requested unit in Context; the conversion was refused.',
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
   * `no-data`: nothing was ingested. `filtered`: points exist but the alignment or a
   * filter dropped them. `no-match`: neither applies.
   */
  kind: 'no-data' | 'filtered' | 'no-match';
  title: string;
  description: string;
  causes: ComparisonEmptyCause[];
};

function filterHint(code: RunComparisonWarningCode, alignment: RunComparisonAlignmentMode) {
  // An absolute read plots ts_utc, where the anchor rewrites nothing and so drops nothing:
  // clearing it would bring no point back (`docs/contracts/run-comparison.md`).
  if (code === 'missing_anchor' && alignment === 'absolute') return null;
  return FILTER_HINTS[code] ?? null;
}

function toCause(
  warning: RunComparisonWarning,
  runNames: Map<string, string> | undefined,
  alignment: RunComparisonAlignmentMode
): ComparisonEmptyCause {
  const runId = typeof warning.detail?.run_id === 'string' ? warning.detail.run_id : null;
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
      description:
        'Their uploads finished without mapping any CSV column to a metric, so there is ' +
        'nothing to plot. Check the upload in the Data Library and review its column mapping.',
      causes: emptyRunWarnings.map((warning) => toCause(warning, runNames, alignment)),
    };
  }

  if (droppingWarnings.length > 0) {
    return {
      kind: 'filtered',
      title: 'Every point was dropped by the current view',
      description:
        'The selected runs hold data, but the alignment or a Context filter excluded all ' +
        'of it. Change the setting named below and the points come back.',
      causes: droppingWarnings.map((warning) => toCause(warning, runNames, alignment)),
    };
  }

  return {
    kind: 'no-match',
    title: 'Nothing to plot for this selection',
    description:
      comparison.metrics.length === 0
        ? 'The selected runs returned no numeric metrics. Try different runs, or clear the ' +
          'metric filter.'
        : 'The selected runs and metrics returned no points. Comparison plots good and ' +
          'suspect points only; points curation marked invalid are never included. Try a ' +
          'different metric.',
    causes: emptyRunWarnings.map((warning) => toCause(warning, runNames, alignment)),
  };
}
