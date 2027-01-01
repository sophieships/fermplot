import type { components } from '@/lib/api/generated/openapi';
import { balanceRoleLabel } from '@/lib/balance-role-labels';
import { limitComparisons } from '@/lib/compare-decimal';
import {
  comparisonFormatter,
  formatMeasurement,
  formatMeasurementBounds,
  type MeasurementFormatter,
  NO_VALUE,
} from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';
import type { ResponseFailureCode } from '@/lib/validation/experiment-responses.schema';
import type {
  Freshness,
  FreshnessReason,
  MatrixValueFilter,
  Outcome,
  PreparedCell,
  PreparedSampleRole,
} from '@/lib/validation/prepared-study.schema';

type BalanceResult = components['schemas']['RetainedBalanceResult'];
type DisplayedBalance = Pick<
  BalanceResult,
  | 'outcome'
  | 'value'
  | 'unit'
  | 'basis'
  | 'reason'
  | 'message'
  | 'missing_terms'
  | 'role'
  | 'time_hours'
  | 'productivity'
  | 'method'
  | 'withdrawal_source'
> & { bounds: Pick<NonNullable<BalanceResult['bounds']>, 'lower' | 'upper'> | null };
type ReasonCode =
  | components['schemas']['ReasonCode']
  | 'balance_role_invalid'
  | 'analytical_withdrawal_missing'
  | 'final_harvest_withdrawal_missing'
  | 'liquid_fraction_missing'
  | 'productivity_outflow_missing';

export const FRESHNESS_LABELS: Record<Freshness, string> = {
  current: 'Current',
  stale: 'Stale',
  uncomputed: 'Not computed',
  unavailable: 'Unavailable',
};

export const FRESHNESS_REASON_LABELS: Record<FreshnessReason | 'convention_changed', string> = {
  convention_changed: 'the analysis convention changed',
  spec_changed: 'the definition changed',
  method_changed: 'the method implementation changed',
  resolver_changed: 'the input resolver changed',
  run_changed: 'the run data changed',
  catalogue_changed: 'the unit catalog changed',
  plan_changed: 'the approved plan changed',
};

export const OUTCOME_LABELS: Record<Outcome, string> = {
  value: 'Value',
  missing: 'No value',
  incompatible: 'Incompatible',
  ambiguous: 'Ambiguous',
};

const REASON_LABELS: Record<ReasonCode, string> = {
  balance_role_invalid: 'the input does not meet the requirements for this role',
  threshold_not_reached: 'no observed reading met this condition',
  calculation_gap:
    'the gap exceeds the declared limit. Choose a shorter interval or review the limit',
  incomplete_sequence: 'a reading is missing, untimed or withheld. Choose a complete interval',
  endpoint_missing: 'a selected time has no eligible reading. Choose exact reading times',
  positive_endpoints_required: 'both readings must be positive for a log change',
  series_limit: 'too many readings. Choose a shorter interval (up to 100,000 readings per input)',
  calculation_censored: 'a detection limit can change this calculation',
  zero_divisor: 'the divisor is zero. Choose a nonzero quantity',
  output_unit_incompatible: 'the observations cannot convert to the requested output unit',
  acquisition_none_eligible: 'no acquisition matched this definition',
  acquisition_ambiguous: 'more than one acquisition matched this definition',
  acquisition_binding_missing: 'this run has no bound acquisition',
  phase_missing: 'the named phase was not recorded for this run',
  phase_repeated: 'the named phase was recorded more than once',
  phase_open: 'the recorded phase has no end',
  phase_binding_missing: 'this run has no bound phase',
  event_missing: 'the named event was not recorded for this run',
  harvest_continuous_run: 'continuous runs have no final harvest',
  analytical_withdrawal_missing: 'an analytical sample is missing its time or volume',
  final_harvest_withdrawal_missing:
    'the final harvest withdrawal has no recorded volume at the event',
  liquid_fraction_missing: 'the supernatant assay needs a declared liquid fraction',
  productivity_outflow_missing:
    'productivity requires liquid outflow accounting for continuous and perfusion runs',
  titer_partner_missing: 'the same-sample assay needed to calculate titer is missing',
  titer_partner_ambiguous: 'multiple same-sample assays can be used to calculate titer',
  event_repeated: 'the named event was recorded more than once',
  event_untimed: 'the recorded event has no timestamp',
  event_span_reversed: 'the end event precedes the start event',
  event_binding_missing: 'this run has no bound event',
  event_kind_mismatch: 'the bound event has a different kind',
  native_time_frame_incompatible: 'the observations and the window use different time frames',
  no_eligible_observations: 'no observation passed the selection',
  endpoint_unreadable: 'the selected reading has no usable value',
  assay_not_detected: 'the selected sample was below detection',
  result_censored: 'the selected reading is a reporting limit',
  no_candidate_within_tolerance: 'no observation fell within the event tolerance',
  non_finite_value: 'the selected observation or result is not a finite number',
  insufficient_rate_observations: 'a rate needs at least three included observations',
  degenerate_rate_time: 'a rate needs at least two distinct included times',
  untimed_observation: 'the selected observation has no time',
  tied_winning_time: 'two observations tie at the winning time',
  tied_winning_candidate: 'two observations tie as the selected candidate',
  no_volume_channel: 'no working volume was recorded',
  no_online_bracket: 'no online readings bracket the selected time',
  bracket_too_wide: 'the readings bracketing the selected time are too far apart',
  insufficient_observations: 'at least two readings are needed in this interval',
  no_shared_interval: 'the inputs do not cover a shared time interval',
  inoculation_event_missing: 'no inoculation event was recorded',
  opening_amount_missing: 'the opening amount is missing',
  non_positive_consumption: 'the amount consumed must be positive',
  non_positive_amount: 'the amount must be positive',
  non_positive_volume: 'the volume must be positive',
  repeated_time: 'more than one observation has the same time',
  decreasing_counter: 'a cumulative counter decreased',
  gassed_level: 'the volume reading includes sparged gas',
  no_offline_bracket: 'no offline readings bracket the selected time',
  out_of_range: 'a value is outside the supported range',
  gas_basis_unresolved: 'the reported gas basis could not be resolved',
  non_positive_outlet_inert: 'the outlet inert gas fraction must be positive',
  non_positive_input: 'the input amount must be positive',
  too_little_consumed_to_judge: 'too little was consumed to assess closure',
  broth_density_missing: 'the run needs a declared broth density',
  end_mass_not_independent: 'the final mass needs an independent measurement',
  delivered_twice: 'the same delivery is recorded twice',
  bottle_reversal: 'the feed bottle mass increased',
  partial_coverage: 'required closure terms are missing',
  calibration_missing: 'a required calibration is missing',
  residual_below_quantification_limit: 'the residual is below the quantification limit',
  output_unit_missing: 'the required output unit is missing from the catalog',
  repeats_disagree: 'the repeated readings disagree',
  solution_deliveries_disjoint: 'the solution deliveries do not share an interval',
};

const UNKNOWN_REASON = 'Unknown reason';

function isReasonCode(reason: string): reason is ReasonCode {
  return Object.hasOwn(REASON_LABELS, reason);
}

function reasonPhrase(reason: string, unknownReason = UNKNOWN_REASON): string {
  return isReasonCode(reason) ? REASON_LABELS[reason] : unknownReason;
}

export function reasonLabel(reason: string): string {
  const label = reasonPhrase(reason);
  return label.charAt(0).toUpperCase() + label.slice(1);
}

type ResponseValueChange = components['schemas']['ResponseValueChange'];

const VALUE_CHANGE_CAUSE_LABELS: Record<ResponseValueChange['causes'][number], string> = {
  release: 'Release',
  catalogue: 'Catalog',
  plan: 'Approved plan',
  data: 'Run data',
};

function exactOutcome(
  outcome: ResponseValueChange['previous_outcome'],
  value: number | null,
  reason: string | null
): string {
  if (outcome === 'value' && value !== null) return String(value);
  const label =
    outcome === 'bounded'
      ? 'Bounded'
      : Object.hasOwn(OUTCOME_LABELS, outcome)
        ? OUTCOME_LABELS[outcome]
        : 'Unknown outcome';
  return reason === null ? label : `${label} (${reasonPhrase(reason, reason)})`;
}

export function valueChangeDetail(change: ResponseValueChange): string {
  const before = exactOutcome(
    change.previous_outcome,
    change.previous_value,
    change.previous_reason
  );
  const after = exactOutcome(change.new_outcome, change.new_value, change.new_reason);
  const causes = change.causes.map((cause) =>
    Object.hasOwn(VALUE_CHANGE_CAUSE_LABELS, cause)
      ? VALUE_CHANGE_CAUSE_LABELS[cause]
      : 'Unknown cause'
  );
  return `was ${before}, now ${after} · ${causes.join(', ')} · ${formatTimestamp(change.created_at)}`;
}

const JOB_FAILURE_TEXT: Readonly<Partial<Record<ResponseFailureCode, string>>> = {
  storage_refused:
    'This workspace has no storage allowance left for results. Ask your administrator to raise it.',
};

/** Plain text for a response job's `failure_code`; a code with no wording is shown as sent. */
export function jobFailureText(code: ResponseFailureCode): string {
  return Object.hasOwn(JOB_FAILURE_TEXT, code) ? (JOB_FAILURE_TEXT[code] ?? code) : code;
}

export const EXCLUSION_LABELS = {
  reference: 'Reference runs',
  archived: 'Archived runs',
  unplanned: 'Runs with no planned unit',
  blank: 'Blanks',
  unclassified: 'Unclassified roles',
  stale: 'Stale values',
  uncomputed: 'Not computed',
  unavailable: 'Unavailable results',
  method_not_runnable: 'Method not runnable',
  missing: 'No value',
  incompatible: 'Incompatible',
  ambiguous: 'Ambiguous',
  bounded: 'Bounded results',
};

type ExclusionReason = keyof typeof EXCLUSION_LABELS;

export const SAMPLE_ROLE_LABELS: Record<PreparedSampleRole, string> = {
  treatment: 'Treatment',
  control: 'Control',
  blank: 'Blank',
  unclassified: 'Unclassified',
};

const UNBLOCKED_LABEL = 'No block declared';

export type CellDisplay = {
  outcome: Outcome | 'bounded' | null;
  text: string;
  detail: string | null;
};

export const SAMPLE_EXCLUSION = 'Analytical samples excluded because draw records are incomplete';

export function excludesAnalyticalSamples(
  result: Pick<DisplayedBalance, 'method' | 'withdrawal_source'>
) {
  return (
    result.method !== 'viable_cell_integrals:v1' && result.withdrawal_source === 'not_supplied'
  );
}

export function balanceDisplay(
  result: Omit<DisplayedBalance, 'unit'> & { unit: string },
  roleLabel: (role: string) => string = balanceRoleLabel,
  format: MeasurementFormatter = formatMeasurement
): CellDisplay {
  const { outcome, value, unit, basis, bounds, reason, missing_terms, role, time_hours } = result;
  const symbol = basis ?? unit;
  const sampling = excludesAnalyticalSamples(result) ? SAMPLE_EXCLUSION : null;
  if (outcome === 'value') {
    const productivity = result.productivity;
    const detail = productivity
      ? [
          sampling,
          productivity.sample_share === null
            ? 'Sample share unavailable'
            : `Sample share ${formatMeasurement(productivity.sample_share * 100, '%')}`,
          productivity.turnaround_label,
          productivity.start_event_kind
            ? `Start event ${humanizeCode(productivity.start_event_kind)}`
            : productivity.start_event_id && `Start event ${productivity.start_event_id}`,
        ]
          .filter(Boolean)
          .join(' · ')
      : sampling;
    return { outcome, text: format(value, symbol), detail };
  }
  const channel =
    role && reason !== 'analytical_withdrawal_missing' ? ` for ${roleLabel(role)}` : '';
  const time = time_hours == null ? '' : ` at ${formatMeasurement(time_hours, 'h')}`;
  if (reason === 'run_fact_acquisition_ambiguous') {
    return { outcome, text: 'Ambiguous', detail: `Multiple acquisitions${channel}${time}` };
  }
  const explanation =
    result.message == null
      ? reason === null
        ? null
        : `${reasonLabel(reason)}${channel}${time}`
      : [result.message, role && role !== 'run.gas_source' && roleLabel(role)]
          .filter(Boolean)
          .join(' · ');
  if (outcome === 'bounded' && bounds !== null) {
    const [lower, upper] = formatMeasurementBounds(bounds.lower, bounds.upper);
    const text =
      lower && bounds.lower === bounds.upper
        ? `Bounded at ${lower}`
        : lower && upper
          ? `${lower} to ${upper}`
          : lower
            ? `≥ ${lower}`
            : upper
              ? `≤ ${upper}`
              : 'Unbounded';
    return { outcome, text, detail: [symbol, explanation, sampling].filter(Boolean).join(' · ') };
  }
  return {
    outcome,
    text: outcome === 'bounded' ? 'Bounded' : OUTCOME_LABELS[outcome],
    detail: missing_terms.length ? `Missing terms: ${missing_terms.join(', ')}` : explanation,
  };
}

/**
 * Reads only what the evaluator retained: a value exists solely for a `value` outcome, and the
 * reason text never guesses one it did not record.
 */
export function scalarDisplay(
  scalar: Pick<
    components['schemas']['RetainedScalarResult'],
    | 'reason'
    | 'outcome'
    | 'value'
    | 'titer_basis'
    | 'titer_partners'
    | 'censoring'
    | 'reporting_limit'
    | 'calculated'
  >,
  output: { symbol: string | null; dimensionless: boolean; unknownReason?: string },
  format: MeasurementFormatter = formatMeasurement
): CellDisplay {
  let detail = scalar.reason === null ? null : reasonPhrase(scalar.reason, output.unknownReason);
  if (scalar.reason === 'result_censored' && scalar.censoring && scalar.reporting_limit != null)
    detail = `Reading ${scalar.censoring === 'left' ? '<' : '>'}${format(scalar.reporting_limit, output.symbol)}`;
  if (scalar.reason === 'titer_partner_missing' || scalar.reason === 'titer_partner_ambiguous') {
    const partner = scalar.titer_basis === 'cell_content' ? 'dry cell weight' : 'broth density';
    const sample = scalar.titer_partners?.[0]?.sample_code;
    detail =
      scalar.reason === 'titer_partner_missing'
        ? `Missing ${partner} for sample ${sample}`
        : `Multiple ${partner} assays for sample ${sample}`;
  }
  if (!Object.hasOwn(OUTCOME_LABELS, scalar.outcome))
    return { outcome: null, text: 'Unknown outcome', detail };
  if (scalar.outcome !== 'value')
    return { outcome: scalar.outcome, text: OUTCOME_LABELS[scalar.outcome], detail };
  return {
    outcome: 'value',
    text: format(scalar.value, output.symbol),
    detail: scalar.calculated ? 'Calculated' : output.dimensionless ? 'dimensionless' : null,
  };
}

/** A value in the column that `filter` tests prints on its side of the threshold. */
export function cellDisplay(
  cell: {
    response_id: string;
    freshness: PreparedCell['freshness'];
    unavailable_reason?: PreparedCell['unavailable_reason'];
    scalar:
      | Pick<components['schemas']['RetainedScalarResult'], 'outcome' | 'reason' | 'value'>
      | (DisplayedBalance & Pick<BalanceResult, 'schema_version'>)
      | null;
    evidence: {
      output_unit: { symbol: string } | null;
      output: { dimensionless: boolean };
    } | null;
  },
  filter: MatrixValueFilter | null | undefined
): CellDisplay {
  if (cell.freshness === 'unavailable')
    return {
      outcome: null,
      text: 'Unavailable',
      detail:
        cell.unavailable_reason === 'method_not_runnable'
          ? 'Method not runnable'
          : 'the retained result can no longer be read',
    };
  if (cell.scalar === null)
    return { outcome: null, text: NO_VALUE, detail: 'no computation has been published' };
  const threshold =
    filter?.kind === 'response' && filter.response_id === cell.response_id ? filter.value : null;
  const format = comparisonFormatter(limitComparisons([cell.scalar.value], { lower: threshold }));
  if ('schema_version' in cell.scalar) return balanceDisplay(cell.scalar, undefined, format);
  return scalarDisplay(
    cell.scalar,
    {
      symbol: cell.evidence?.output_unit?.symbol ?? null,
      dimensionless: Boolean(cell.evidence?.output.dimensionless),
      unknownReason: 'Reason unknown',
    },
    format
  );
}

export function freshnessDetail(
  cell: Pick<PreparedCell, 'freshness' | 'freshness_reasons'>
): string {
  const label = Object.hasOwn(FRESHNESS_LABELS, cell.freshness)
    ? FRESHNESS_LABELS[cell.freshness]
    : 'Unknown freshness';
  if (!cell.freshness_reasons.length) return label;
  return `${label}: ${cell.freshness_reasons.map((code) => (Object.hasOwn(FRESHNESS_REASON_LABELS, code) ? FRESHNESS_REASON_LABELS[code] : 'an input changed')).join(', ')}`;
}

type FilterCoverage = components['schemas']['FilterCoverage'];
type PreparedFactorColumn = components['schemas']['PreparedFactorColumn'];
type FilterMatrix = Pick<
  components['schemas']['PreparedStudy'],
  'factor_columns' | 'filter_coverage' | 'filtered_runs' | 'selection' | 'totals'
>;

export function matrixFilterCoverageText(matched: number, coverage: FilterCoverage): string {
  return `${matched} matched · ${coverage.evaluated_runs} evaluated · ${coverage.not_evaluable_runs} not evaluable`;
}

export function matrixEmptyMessage(matrix: FilterMatrix): string {
  if (matrix.totals.runs === 0) return 'No runs selected.';
  if (matrix.filter_coverage?.evaluated_runs === 0)
    return 'No runs could be evaluated for this table filter.';
  if (matrix.filtered_runs === 0)
    return matrix.filter_coverage
      ? 'No runs match this table filter.'
      : 'No matches were recorded for this table filter.';
  return 'No runs on this page.';
}

export function factorColumnLabel(
  column: PreparedFactorColumn,
  columns: readonly PreparedFactorColumn[]
): string {
  const sameName = columns.filter((entry) => entry.factor_name === column.factor_name);
  return sameName.length > 1
    ? `${column.factor_name} ${sameName.findIndex((entry) => entry.factor_version_id === column.factor_version_id) + 1}`
    : column.factor_name;
}

export function matrixFilterExclusionReason(
  reason: components['schemas']['FilterExclusion']['reason'],
  matrix: Pick<FilterMatrix, 'factor_columns' | 'selection'>
): string {
  if (reason.kind === 'factor') {
    const columns = matrix.factor_columns ?? [];
    const column = columns.find((entry) => entry.factor_version_id === reason.factor_version_id);
    const label = column ? factorColumnLabel(column, columns) : 'the selected factor';
    const source = matrix.selection.condition_kind ? `${matrix.selection.condition_kind} ` : '';
    return `Missing ${source}value for ${label}`;
  }
  const details = [];
  if (reason.freshness !== 'current') details.push(freshnessDetail(reason));
  if (reason.unavailable_reason)
    details.push(
      reason.unavailable_reason === 'method_not_runnable'
        ? 'Method not runnable'
        : 'the retained result can no longer be read'
    );
  if (reason.outcome_reason) details.push(reasonLabel(reason.outcome_reason));
  if (reason.failure_code)
    details.push(`Latest job failed: ${jobFailureText(reason.failure_code)}`);
  return details.join(' · ') || 'No current numeric value';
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
