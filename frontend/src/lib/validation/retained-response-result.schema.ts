import { z } from 'zod';
import { CountSchema, DigestSchema, JsonValueSchema, UuidSchema } from './common.schema';
import { MethodNameSchema, TiterBasisSchema } from './experiment-responses.schema';

export const OutcomeSchema = z.enum(['value', 'missing', 'incompatible', 'ambiguous']);
export const ReasonCodeSchema = z.enum([
  'threshold_not_reached',
  'calculation_gap',
  'incomplete_sequence',
  'repeated_time',
  'insufficient_observations',
  'endpoint_missing',
  'positive_endpoints_required',
  'series_limit',
  'calculation_censored',
  'zero_divisor',
  'output_unit_incompatible',
  'acquisition_none_eligible',
  'acquisition_ambiguous',
  'acquisition_binding_missing',
  'phase_missing',
  'phase_repeated',
  'phase_open',
  'phase_binding_missing',
  'event_missing',
  'harvest_continuous_run',
  'titer_partner_missing',
  'titer_partner_ambiguous',
  'event_repeated',
  'event_untimed',
  'event_binding_missing',
  'event_span_reversed',
  'event_kind_mismatch',
  'native_time_frame_incompatible',
  'no_eligible_observations',
  'no_candidate_within_tolerance',
  'endpoint_unreadable',
  'assay_not_detected',
  'result_censored',
  'non_finite_value',
  'insufficient_rate_observations',
  'degenerate_rate_time',
  'untimed_observation',
  'tied_winning_time',
  'tied_winning_candidate',
]);
export const BalanceMethodSchema = z.enum([
  'net_formation:v1',
  'volumetric_productivity:v1',
  'yield:v1',
  'growth_rate_on_amounts:v1',
  'specific_rate:v1',
  'mean_specific_rate:v1',
  'viable_cell_integrals:v1',
  'closure:v1',
  'mass_closure:v1',
]);
export const BalanceReasonSchema = z.string();

const RetainedAccountingSchema = z.object({
  quality_excluded: CountSchema,
  missing_value: CountSchema,
  untimed: CountSchema,
  outside_window: CountSchema,
  non_finite: CountSchema,
  included: CountSchema,
  nonpositive: CountSchema.optional(),
});

const rateFitShape = {
  n: CountSchema,
  r_squared: z.number().finite().min(0).max(1).nullable(),
  r_squared_reason: z.enum(['constant_response', 'fit_unavailable']).nullable(),
  actual_start_hours: z.number().finite().nullable(),
  actual_end_hours: z.number().finite().nullable(),
};

function consistentFit(fit: {
  n: number;
  r_squared: number | null;
  r_squared_reason: string | null;
  actual_start_hours: number | null;
  actual_end_hours: number | null;
}) {
  return (
    (fit.r_squared === null) === (fit.r_squared_reason !== null) &&
    (fit.n === 0
      ? fit.actual_start_hours === null && fit.actual_end_hours === null
      : fit.actual_start_hours !== null &&
        fit.actual_end_hours !== null &&
        fit.actual_start_hours <= fit.actual_end_hours)
  );
}

const FIT_MESSAGE = 'Fit evidence needs consistent R² and included bounds.';

const RetainedRateFitV1Schema = z.object(rateFitShape).refine(consistentFit, FIT_MESSAGE);

const RetainedRateFitSchema = z
  .object({
    ...rateFitShape,
    standard_error: z.number().finite().min(0).nullable(),
    degrees_of_freedom: z.number().int().min(1).nullable(),
    residual_autocorrelation: z.number().min(-1).max(1).nullable(),
    standard_error_reason: z
      .enum(['autocorrelated_residuals', 'insufficient_distinct_times', 'fit_unavailable'])
      .nullable(),
  })
  .refine(consistentFit, FIT_MESSAGE)
  .refine(
    (fit) => (fit.standard_error === null) === (fit.standard_error_reason !== null),
    'A standard error needs a value or its withheld reason.'
  );

export const RateIntervalSchema = z.object({
  interval_low: z.number().finite().nullable(),
  interval_high: z.number().finite().nullable(),
});

const ReadingSchema = z.object({
  instant: z.string().optional(),
  hours: z.number().finite().nullable(),
  value: z.number().finite().nullable(),
  sample: UuidSchema.nullable(),
  reason: z.string().nullable(),
});

export const RetainedScalarResultSchema = z
  .object({
    run_id: UuidSchema,
    method: MethodNameSchema,
    outcome: OutcomeSchema,
    accounting: RetainedAccountingSchema,
    value: z.number().finite().nullable(),
    reason: ReasonCodeSchema.nullable(),
    origin_ids: z.array(z.string()).max(8),
    tie_count: CountSchema.nullable(),
    time_hours: z.number().finite().nullable(),
    event_time_hours: z.number().finite().nullable(),
    distance_hours: z.number().finite().nullable(),
    calculated: z
      .object({
        formula: z.string(),
        left: z.array(ReadingSchema),
        right: z.array(ReadingSchema),
        series: z.array(ReadingSchema).optional(),
        omitted: CountSchema,
      })
      .optional(),
    censoring: z.enum(['left', 'right']).optional(),
    reporting_limit: z.number().finite().optional(),
    evaluator_version: z.union([
      z.literal(1),
      z.literal(2),
      z.literal(3),
      z.literal(4),
      z.literal(5),
      z.literal(6),
      z.literal(7),
    ]),
    implementation_digest: DigestSchema,
    titer_basis: TiterBasisSchema.optional(),
    titer_partners: z
      .array(
        z.object({
          sample_id: UuidSchema.nullable(),
          sample_code: z.string().nullable(),
          assay_result_id: UuidSchema.nullable(),
          value: z.number().finite().nullable(),
          ambiguous: z.boolean(),
        })
      )
      .max(8)
      .optional(),
    fit: z.union([RetainedRateFitSchema, RetainedRateFitV1Schema]).optional(),
  })
  .refine(
    (scalar) =>
      !scalar.fit || (scalar.method === 'rate:v1' && scalar.fit.n === scalar.accounting.included),
    'Rate fit n must equal included observations.'
  )
  .refine(
    (scalar) => !scalar.fit || 'standard_error' in scalar.fit === scalar.evaluator_version >= 2,
    'Rate fit evidence must match its evaluator version.'
  );

const EvidenceRecordSchema = z.record(z.string(), JsonValueSchema);

export function balanceOutcomeMatchesPayload({
  outcome,
  value,
  bounds,
}: {
  outcome: string;
  value: number | null;
  bounds: unknown;
}) {
  return (
    (outcome === 'value') === (value !== null) && (outcome === 'bounded') === (bounds !== null)
  );
}

export const RetainedBalanceResultSchema = z
  .strictObject({
    schema_version: z.literal(2),
    run_id: UuidSchema,
    method: BalanceMethodSchema,
    implementation_digest: DigestSchema,
    outcome: z.enum([...OutcomeSchema.options, 'bounded']),
    value: z.number().nullable(),
    reason: BalanceReasonSchema.nullable(),
    message: z.string().nullable().optional(),
    role: z.string().nullable(),
    time_hours: z.number().nullable(),
    segment_start_hours: z.number().nullable(),
    segment_end_hours: z.number().nullable(),
    actual_start_hours: z.number().nullable(),
    actual_end_hours: z.number().nullable(),
    species: z.string().nullable(),
    inoculation_event_count: CountSchema.nullable(),
    sources: z.array(z.string()),
    solution: z.string().nullable(),
    size_g: z.number().nullable(),
    calculated: z
      .object({
        formula: z.string(),
        left: z.array(ReadingSchema),
        right: z.array(ReadingSchema),
        series: z.array(ReadingSchema).optional(),
        omitted: CountSchema,
      })
      .optional(),
    evaluator_version: CountSchema,
    unit: z.enum([
      '1',
      'g',
      '1/h',
      'g/(g·h)',
      'g/(L·h)',
      'pg/cell/day',
      'pmol/cell/day',
      'cells·day',
    ]),
    basis: z.enum(['g/g', 'mol/mol']).nullable(),
    bounds: z
      .object({
        lower: z.number().nullable(),
        upper: z.number().nullable(),
        assays: z.array(
          z.object({
            assay_origin: z.string(),
            time_hours: z.number(),
            reporting_limit_g_per_l: z.number(),
          })
        ),
      })
      .nullable(),
    display_value: z.number().nullable(),
    volume_source: z
      .enum(['measured', 'weight_over_density', 'controller', 'reconstructed'])
      .nullable(),
    withdrawal_source: z.enum(['channel', 'samples', 'not_supplied']).nullable(),
    deliveries: z.record(
      z.string(),
      z.array(
        z.object({
          solution: z.string(),
          rate_basis: z.enum(['vessel', 'current_volume', 'initial_volume']),
          initial_volume_l: z.number().nullable(),
        })
      )
    ),
    ignored_delivered_species: z.array(z.string()),
    accounting: z.record(
      z.string(),
      RetainedAccountingSchema.extend({
        nonpositive: CountSchema,
        pooled_groups: CountSchema,
        pooled_readings: CountSchema,
      })
    ),
    unread_inputs: z.array(z.string()),
    repeat_groups: z.record(z.string(), z.array(EvidenceRecordSchema)),
    repeat_disagreements: z.record(
      z.string(),
      z.array(
        z.object({
          time_hours: z.number(),
          level: z.enum(['injections', 'aliquots', 'samples']),
          relative_spread: z.union([z.number(), z.string()]).nullable(),
          threshold: z.number(),
          withheld: z.boolean(),
          readings: z.array(EvidenceRecordSchema),
        })
      )
    ),
    calibrations: z.record(z.string(), EvidenceRecordSchema),
    opening_amount: EvidenceRecordSchema.nullable(),
    volume_correction: EvidenceRecordSchema.nullable(),
    operation_mode: z.string().nullable(),
    sample_share_warnings: z.array(z.object({ time_hours: z.number(), share: z.number() })),
    sample_order_assumption: z
      .strictObject({
        coincident_sample_times: CountSchema,
        coincident_addition_times: CountSchema.optional(),
        rule_id: z.string(),
        rule_version: CountSchema,
      })
      .nullable(),
    volume_warning: z.string().nullable(),
    fit: RetainedRateFitSchema.nullable(),
    interval_covers: z.literal('scatter_about_fit').nullable(),
    interval_withheld: z.literal('not_propagated_through_balance').nullable(),
    coverage: z.enum(['complete', 'partial']).nullable(),
    missing_terms: z.array(z.string()),
    closure: EvidenceRecordSchema.nullable(),
    mass_closure: EvidenceRecordSchema.nullable(),
    gas: EvidenceRecordSchema.nullable(),
    productivity: z
      .strictObject({
        sample_share: z.number().min(0).nullable(),
        turnaround_label: z.literal('excludes turnaround').nullable().optional(),
        start_event_id: UuidSchema.nullable().optional(),
        start_event_kind: z.string().nullable().optional(),
      })
      .nullable()
      .optional(),
    viable_cell_integrals: z
      .strictObject({
        ivcc_cell_days: z.number(),
        ivcd_cell_days_per_l: z.number(),
        reported: z
          .strictObject({
            time_hours: z.number(),
            value_cell_days_per_l: z.number(),
            reading_times_hours: z.array(z.number()).optional(),
          })
          .nullable(),
        reported_reason: z.string().nullish(),
      })
      .nullable()
      .optional(),
  })
  .refine(balanceOutcomeMatchesPayload, 'The balance outcome must match its value or bounds.');

export const RetainedResponseResultSchema = z.union([
  RetainedBalanceResultSchema,
  RetainedScalarResultSchema,
]);
