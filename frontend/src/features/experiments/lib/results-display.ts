import { formatMeasurement, NO_VALUE } from '@/lib/format-measurement';
import type {
  Freshness,
  FreshnessReason,
  Outcome,
  PreparedCell,
  PreparedSampleRole,
  ReasonCode,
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
  non_finite_value: 'the selected observation is not a finite number',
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

export type CellDisplay = {
  outcome: Outcome | null;
  text: string;
  detail: string | null;
};

/**
 * Reads only what the server retained: a value exists solely for a `value` outcome, and the
 * reason text never guesses one the evaluator did not record.
 */
export function cellDisplay(cell: PreparedCell): CellDisplay {
  if (cell.freshness === 'unavailable')
    return {
      outcome: null,
      text: 'Unavailable',
      detail: 'the retained result can no longer be read',
    };
  if (cell.scalar === null)
    return { outcome: null, text: NO_VALUE, detail: 'no computation has been published' };
  const detail = cell.scalar.reason === null ? null : REASON_LABELS[cell.scalar.reason];
  if (cell.scalar.outcome !== 'value')
    return { outcome: cell.scalar.outcome, text: OUTCOME_LABELS[cell.scalar.outcome], detail };
  const unit = cell.evidence?.output_unit?.symbol ?? null;
  return {
    outcome: 'value',
    text: formatMeasurement(cell.scalar.value, unit),
    detail: cell.evidence?.output.dimensionless ? 'dimensionless' : null,
  };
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
