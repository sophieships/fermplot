import { formatMeasurement, NO_VALUE } from '@/lib/format-measurement';
import type {
  Freshness,
  FreshnessReason,
  Outcome,
  PreparedCell,
  PreparedSampleRole,
  ReasonCode,
  RetainedScalarResult,
} from '@/lib/validation/prepared-study.schema';
import type { ResponseJobState } from '@/lib/validation/experiment-responses.schema';
import type { ExclusionReason } from '@/lib/validation/study-summary.schema';

export const FRESHNESS_LABELS: Record<Freshness, string> = {
  current: 'Current',
  stale: 'Stale',
  uncomputed: 'Not computed',
  unavailable: 'Unavailable',
};

export const FRESHNESS_REASON_LABELS: Record<FreshnessReason, string> = {
  spec_changed: 'the definition changed',
  method_changed: 'the method implementation changed',
  resolver_changed: 'the input resolver changed',
  run_changed: 'the run data changed',
  catalogue_changed: 'the unit catalogue changed',
  plan_changed: 'the approved plan changed',
};

export const OUTCOME_LABELS: Record<Outcome, string> = {
  value: 'Value',
  missing: 'No value',
  incompatible: 'Incompatible',
  ambiguous: 'Ambiguous',
};

export const REASON_LABELS: Record<ReasonCode, string> = {
  output_unit_incompatible: 'the observations cannot convert to the requested output unit',
  acquisition_none_eligible: 'no acquisition matched this definition',
  acquisition_ambiguous: 'more than one acquisition matched this definition',
  acquisition_binding_missing: 'this run has no bound acquisition',
  phase_missing: 'the named phase was not recorded for this run',
  phase_repeated: 'the named phase was recorded more than once',
  phase_open: 'the recorded phase has no end',
  phase_binding_missing: 'this run has no bound phase',
  event_missing: 'the named event was not recorded for this run',
  event_repeated: 'the named event was recorded more than once',
  event_untimed: 'the recorded event has no timestamp',
  event_binding_missing: 'this run has no bound event',
  native_time_frame_incompatible: 'the observations and the window use different time frames',
  no_eligible_observations: 'no observation passed the selection',
  no_candidate_within_tolerance: 'no observation fell within the event tolerance',
  non_finite_value: 'the selected observation or result is not a finite number',
  insufficient_rate_observations: 'a rate needs at least three included observations',
  degenerate_rate_time: 'a rate needs at least two distinct included times',
  untimed_observation: 'the selected observation has no time',
  tied_winning_time: 'two observations tie at the winning time',
  tied_winning_candidate: 'two observations tie as the selected candidate',
};

export const JOB_STATE_LABELS: Record<ResponseJobState, string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

const JOB_FAILURE_TEXT: Readonly<Record<string, string>> = {
  storage_refused:
    'This workspace has no storage allowance left for results. Ask your administrator to raise it.',
};

/** Plain text for a response job's `failure_code`; a code with no wording is shown as sent. */
export function jobFailureText(code: string): string {
  return JOB_FAILURE_TEXT[code] ?? code;
}

export const EXCLUSION_LABELS: Record<ExclusionReason, string> = {
  reference: 'Reference runs',
  archived: 'Archived runs',
  unplanned: 'Runs with no planned unit',
  blank: 'Blanks',
  unclassified: 'Unclassified roles',
  stale: 'Stale values',
  uncomputed: 'Not computed',
  unavailable: 'Unavailable results',
  missing: 'No value',
  incompatible: 'Incompatible',
  ambiguous: 'Ambiguous',
};

export const SAMPLE_ROLE_LABELS: Record<PreparedSampleRole, string> = {
  treatment: 'Treatment',
  control: 'Control',
  blank: 'Blank',
  unclassified: 'Unclassified',
};

const UNBLOCKED_LABEL = 'No block declared';

/** The recorded identity of one acquisition, without inventing labels it does not carry. */
export function acquisitionLabel(acquisition: {
  id: string;
  source_kind: 'timeseries' | 'assay';
  instrument_label: string | null;
  channel_label: string | null;
  technical_replicate_label: string | null;
}): string {
  return [
    acquisition.source_kind === 'assay' ? 'Assay acquisition' : 'Time-series acquisition',
    acquisition.instrument_label,
    acquisition.channel_label,
    acquisition.technical_replicate_label,
    acquisition.id,
  ]
    .filter(Boolean)
    .join(' · ');
}

export type CellDisplay = {
  outcome: Outcome | null;
  text: string;
  detail: string | null;
};

/**
 * Reads only what the evaluator retained: a value exists solely for a `value` outcome, and the
 * reason text never guesses one it did not record.
 */
export function scalarDisplay(
  scalar: RetainedScalarResult,
  output: { symbol: string | null; dimensionless: boolean }
): CellDisplay {
  const detail = scalar.reason === null ? null : REASON_LABELS[scalar.reason];
  if (scalar.outcome !== 'value')
    return { outcome: scalar.outcome, text: OUTCOME_LABELS[scalar.outcome], detail };
  return {
    outcome: 'value',
    text: formatMeasurement(scalar.value, output.symbol),
    detail: output.dimensionless ? 'dimensionless' : null,
  };
}

export function cellDisplay(cell: PreparedCell): CellDisplay {
  if (cell.freshness === 'unavailable')
    return {
      outcome: null,
      text: 'Unavailable',
      detail: 'the retained result can no longer be read',
    };
  if (cell.scalar === null)
    return { outcome: null, text: NO_VALUE, detail: 'no computation has been published' };
  return scalarDisplay(cell.scalar, {
    symbol: cell.evidence?.output_unit?.symbol ?? null,
    dimensionless: Boolean(cell.evidence?.output.dimensionless),
  });
}

export function freshnessDetail(cell: PreparedCell): string {
  const label = FRESHNESS_LABELS[cell.freshness];
  if (!cell.freshness_reasons.length) return label;
  return `${label}: ${cell.freshness_reasons.map((code) => FRESHNESS_REASON_LABELS[code]).join(', ')}`;
}

export function blockLabel(label: string | null): string {
  return label ?? UNBLOCKED_LABEL;
}

export function exclusionEntries(
  exclusions: Partial<Record<ExclusionReason, number>>
): Array<[ExclusionReason, number]> {
  return (Object.keys(EXCLUSION_LABELS) as ExclusionReason[])
    .map((reason): [ExclusionReason, number] => [reason, exclusions[reason] ?? 0])
    .filter(([, count]) => count > 0);
}
