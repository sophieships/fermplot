import { z } from 'zod';
import {
  CountSchema,
  DatetimeSchema,
  DigestSchema,
  QualitySchema,
  RunDataRevisionSchema,
  UuidSchema,
} from './common.schema';
import { RevisionSchema } from './experiments.schema';
import { MAX_OVERLAY_METRICS } from './runs.schema';
import {
  AcquisitionReadSchema,
  EventKindCodeSchema,
  EventOccurrenceSchema,
  SeriesDescriptorSchema,
  SeriesViewSchema,
} from './series.schema';
import {
  EventAlignmentSchema,
  RunComparisonMissingSeriesSchema,
  SourceEvidenceSchema,
} from './series-evidence.schema';

export const TREATMENT_COMPARISON_KIND = 'treatment_comparison:v1' as const;
/** The most charts one saved comparison, and one published report, may hold. */
export const TREATMENT_COMPARISON_PANEL_MAX = 24;

const NumberSchema = z.number().finite();
const NumbersSchema = z.array(NumberSchema.nullable());

const TimeRequestSchema = z.strictObject({
  metric_code: z.string().min(1),
  requested_hours: NumberSchema,
});

const RequestSchema = z.strictObject({
  run_ids: z.array(UuidSchema).min(1),
  metrics: z.array(z.string().min(1)).nullish(),
  alignment: z.literal('relative'),
  // Absent asks for the earliest timed event and null for no event, so neither may become the other.
  event_anchor_kind: EventKindCodeSchema.nullish(),
  occurrence: EventOccurrenceSchema.nullish(),
  phase_filter: z.string().nullish(),
  requested_unit: z.string().nullish(),
  quality: z.array(QualitySchema).nullish(),
  max_points_per_series: z.number().int(),
  compatibility_mode: z.enum(['warn', 'strict']),
  at_times: z.array(TimeRequestSchema).optional(),
});

const SummaryColumnSchema = z.strictObject({
  metric_code: z.string().min(1),
  aggregation: z.enum(['last', 'min', 'max', 'mean', 'at_t']),
  requested_hours: NumberSchema.nullish(),
});

const DisplaySchema = z
  .strictObject({
    spread: z.enum(['sd', 'ci', 'range']),
    units: z.enum(['strict', 'warn']),
    view: z.enum(['grid', 'overlay']),
    panel_ids: z.array(z.string().min(1)).min(1).max(TREATMENT_COMPARISON_PANEL_MAX),
    summary_columns: z.array(SummaryColumnSchema).max(64),
  })
  .refine(({ view, panel_ids }) => view === 'grid' || panel_ids.length <= MAX_OVERLAY_METRICS, {
    path: ['panel_ids'],
    message: `Overlay draws up to ${MAX_OVERLAY_METRICS} charts.`,
  });

export const TreatmentComparisonDefinitionSchema = z.strictObject({
  request: RequestSchema,
  display: DisplaySchema,
  capture: z.strictObject({
    fingerprint: DigestSchema,
    catalog_fingerprint: DigestSchema,
    input_revisions: z.array(RunDataRevisionSchema).min(1),
    // The fingerprint does not cover the times the reviewed comparison read.
    at_times: z.array(TimeRequestSchema).optional(),
  }),
});

const TreatmentSchema = z.strictObject({
  id: z.string().min(1),
  label: z.string(),
  kind: z.enum([
    'planned',
    'incomplete_planned_values',
    'retired_unit',
    'no_binding',
    'reference_run',
  ]),
  factor_values: z.array(
    z.strictObject({
      factor_id: UuidSchema,
      factor_version_id: UuidSchema,
      factor_name: z.string(),
      value_numeric: z.string().nullable(),
      value_categorical: z.string().nullable(),
      unit_id: UuidSchema.nullable(),
      unit_symbol: z.string().nullable(),
      dimensionless: z.boolean(),
    })
  ),
  run_ids: z.array(UuidSchema),
});

const SourceKindSchema = z.enum(['timeseries', 'assay']);

const GridSchema = z.strictObject({
  panel_id: z.string().min(1),
  panel: z.strictObject({
    metric_code: z.string().min(1),
    metric_id: UuidSchema,
    metric_version: z.number().int().nullable(),
    unit_id: UuidSchema.nullable(),
    unit_symbol: z.string().nullable(),
    method: z.string().nullable(),
    basis: z.string().nullable(),
    source_kind: SourceKindSchema,
    frame: z.enum(['run_relative', 'anchor_relative']),
  }),
  times: z.array(NumberSchema),
});

const LineSchema = z.strictObject({
  panel_id: z.string().min(1),
  treatment_id: z.string().min(1),
  run_ids: z.array(UuidSchema),
  excluded_runs: z.array(
    z.strictObject({
      run_id: UuidSchema,
      reason: z.enum(['multiple_series', 'no_anchor', 'no_readings']),
    })
  ),
  n: z.array(CountSchema),
  mean: NumbersSchema,
  sd: NumbersSchema,
  min: NumbersSchema,
  max: NumbersSchema,
});

const StatisticsSchema = z.strictObject({
  n: CountSchema,
  mean: NumberSchema.nullable(),
  sd: NumberSchema.nullable(),
  min: NumberSchema.nullable(),
  max: NumberSchema.nullable(),
});

const TimeReasonSchema = z.enum([
  'missing_anchor',
  'missing_absolute_timestamps',
  'missing_relative_time',
  'multiple_series',
  'no_value',
  'out_of_tolerance',
  'tie',
  'incompatible_series',
]);

const TimeResultSchema = StatisticsSchema.extend({
  treatment_id: z.string().min(1),
  metric_code: z.string().min(1),
  requested_hours: NumberSchema,
  unit: z.string().nullable(),
  excluded_runs: z.array(z.strictObject({ run_id: UuidSchema, reason: TimeReasonSchema })),
});

const SummaryInputSchema = z.strictObject({
  panel_id: z.string().min(1),
  members: z.array(
    z.strictObject({
      run_id: UuidSchema,
      acquisition_id: UuidSchema,
      summary: z
        .strictObject({
          last: NumberSchema.nullable(),
          min: NumberSchema,
          max: NumberSchema,
          mean: NumberSchema,
          last_tie_count: z.number().int().min(1),
          hours_basis: z.enum(['first_sample', 'anchor']).optional(),
          first_hours: z.number().finite().optional(),
          last_hours: z.number().finite().optional(),
          min_hours: z.number().finite().optional(),
          max_hours: z.number().finite().optional(),
        })
        .nullable(),
    })
  ),
});

const TimeInputSchema = TimeRequestSchema.extend({
  identities: z.array(
    z.strictObject({
      source_kind: SourceKindSchema,
      metric_version: z.number().int().nullable(),
      unit_id: UuidSchema.nullable(),
      method: z.string().nullable(),
      basis: z.string().nullable(),
    })
  ),
  cells: z.array(
    z.strictObject({
      run_id: UuidSchema,
      series_count: CountSchema,
      acquisition_id: UuidSchema.nullable(),
      unit: z.string().nullable(),
      value: NumberSchema.nullable(),
      observation_hours: NumberSchema.nullable(),
      distance_hours: NumberSchema.nullable(),
      tie_count: CountSchema,
      reason: TimeReasonSchema.nullable(),
      identity: CountSchema.nullable(),
    })
  ),
});

const OriginSchema = z.looseObject({ kind: z.string() }).nullable();

export const TreatmentComparisonPayloadSchema = z
  .strictObject({
    kind: z.literal(TREATMENT_COMPARISON_KIND),
    schema_version: z.literal(1),
    request: RequestSchema,
    display: DisplaySchema,
    calculation_version: z.number().int().positive(),
    fingerprint: DigestSchema,
    catalog_fingerprint: DigestSchema,
    catalog_rows_fingerprint: DigestSchema,
    catalogue_epoch: RevisionSchema,
    experiment: z.strictObject({
      id: UuidSchema,
      name: z.string(),
      context_revision: RevisionSchema,
    }),
    input_revisions: z.array(RunDataRevisionSchema).min(1),
    runs: z.array(
      z.strictObject({
        id: UuidSchema,
        name: z.string(),
        data_revision: RevisionSchema,
        origin_ts_utc: DatetimeSchema.nullable(),
        origin_kind: z.string().nullable(),
        view: SeriesViewSchema,
      })
    ),
    metrics: z.array(
      z.strictObject({
        measurement_category: z
          .enum(['process_variable', 'offline_assay', 'calculated', 'derived'])
          .nullable(),
        variable_name: z.string().min(1),
        variable_display_name: z.string(),
        units: z.array(z.string()),
        run_ids: z.array(UuidSchema),
      })
    ),
    alignment: z.strictObject({
      mode: z.enum(['relative', 'absolute']),
      x_field: z.enum(['times', 'timestamps']),
      sparse: z.literal(true),
      interpolation: z.enum(['none', 'linear_bracketed']),
    }),
    event_alignment: EventAlignmentSchema.nullable(),
    anchor_origin: OriginSchema,
    occurrence_origin: OriginSchema,
    treatments: z.array(TreatmentSchema),
    treatment_grids: z.array(GridSchema),
    treatment_series: z.array(LineSchema),
    treatment_summaries: z.array(
      z.strictObject({
        panel_id: z.string().min(1),
        treatment_id: z.string().min(1),
        last: StatisticsSchema,
        min: StatisticsSchema,
        max: StatisticsSchema,
        mean: StatisticsSchema,
      })
    ),
    t_quantiles: z.record(z.string().regex(/^\d+$/), NumberSchema),
    at_time_results: z.array(TimeResultSchema),
    missing_series: z.array(RunComparisonMissingSeriesSchema),
    quality_filter: z.array(QualitySchema),
    quality_exclusions: z.array(
      z.strictObject({
        descriptor: SeriesDescriptorSchema,
        run_id: UuidSchema,
        variable_name: z.string(),
        unit: z.string().nullable(),
        quality: QualitySchema,
        count: CountSchema,
      })
    ),
    eligibility_exclusions: z.array(
      z.strictObject({
        run_id: UuidSchema,
        acquisition_id: UuidSchema.nullable(),
        measurement_type_id: UuidSchema.nullable(),
        variable_name: z.string().nullable(),
        unit_id: UuidSchema.nullable(),
        unit: z.string().nullable(),
        ineligibility_reason: z.enum([
          'acquisition_unresolved',
          'metric_identity_unresolved',
          'observation_withheld',
          'evidence_unresolved',
          'unit_provenance_missing',
          'metric_lineage_mismatch',
          'unit_lineage_mismatch',
          'mapping_unconfirmed',
          'reported_unit_unresolved',
          'reported_unit_incompatible',
          'reported_unit_missing',
          'canonical_unit_missing',
          'source_unit_assumed',
          'unit_evidence_unreviewed',
          'gas_flow_unchecked',
          'result_censored',
        ]),
        count: CountSchema,
      })
    ),
    warnings: z.array(
      z.strictObject({
        code: z.enum([
          'unit_mismatch',
          'basis_mismatch',
          'method_mismatch',
          'missing_anchor',
          'missing_phase',
          'unsafe_conversion',
          'series_downsampled',
          'missing_absolute_timestamps',
          'metadata_incomplete',
          'missing_relative_time',
          'import_gap',
          'non_numeric_skipped',
          'no_curated_measurements',
        ]),
        message: z.string(),
        detail: z.record(z.string(), z.unknown()),
      })
    ),
    retained_point_count: CountSchema,
    summary_inputs: z.array(SummaryInputSchema),
    time_inputs: z.array(TimeInputSchema),
    // An acquisition entered by hand has entries and no source file.
    acquisitions: z.array(
      AcquisitionReadSchema.extend({
        data_source_ids: z.array(UuidSchema),
        manual_entry_ids: z.array(UuidSchema),
      })
    ),
    sources: z.array(SourceEvidenceSchema),
  })
  .superRefine((payload, ctx) => {
    const refuse = (path: (string | number)[], message: string) =>
      ctx.addIssue({ code: 'custom', path, message });
    const cells = payload.treatment_grids.flatMap((grid) =>
      payload.treatments.map(({ id }) => ({ grid, treatment: id }))
    );
    if (payload.treatment_series.length !== cells.length)
      refuse(['treatment_series'], 'Each saved chart needs one line for each treatment');
    payload.treatment_series.forEach((line, index) => {
      const cell = cells[index];
      if (line.panel_id !== cell?.grid.panel_id || line.treatment_id !== cell.treatment)
        refuse(['treatment_series', index], 'A line must belong to its saved chart and treatment');
      else if (
        [line.n, line.mean, line.sd, line.min, line.max].some(
          (column) => column.length !== cell.grid.times.length
        )
      )
        refuse(['treatment_series', index], 'Every column must have one value for each grid time');
    });
    const saved = new Set(payload.treatment_grids.map(({ panel_id }) => panel_id));
    if (payload.display.panel_ids.some((id) => !saved.has(id)))
      refuse(['display', 'panel_ids'], 'Every displayed chart must be saved');
  });

export type TreatmentComparisonDefinition = z.infer<typeof TreatmentComparisonDefinitionSchema>;
export type TreatmentComparisonPayload = z.infer<typeof TreatmentComparisonPayloadSchema>;
