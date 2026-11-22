import { ObservationOriginSchema, SeriesDescriptorSchema } from './series.schema';
import { z } from 'zod';
import {
  commandReceiptSchema,
  CountSchema,
  DatetimeSchema,
  QualitySchema,
  UuidSchema,
} from './common.schema';

const MetadataSchema = z.record(z.string(), z.unknown());
const ValueJsonSchema = z.union([MetadataSchema, z.array(z.unknown())]);

export const SampleReadSchema = z.object({
  id: UuidSchema,
  run_id: UuidSchema,
  data_source_id: UuidSchema.nullable().optional(),
  sample_code: z.string().min(1),
  sample_name: z.string().nullable().optional(),
  sample_time_hours: z.number().nullable().optional(),
  sample_ts_utc: DatetimeSchema.nullable().optional(),
  sample_ts_raw: z.string().nullable().optional(),
  timezone: z.string().nullable().optional(),
  time_source: z.string().min(1),
  source_type: z.string().nullable().optional(),
  run_event_id: UuidSchema.nullable().optional(),
  phase_label: z.string().nullable().optional(),
  metadata: MetadataSchema.nullable().optional(),
  created_at: DatetimeSchema,
  updated_at: DatetimeSchema,
});

export const SampleCreateRequestSchema = z
  .object({
    sample_code: z.string().min(1),
    sample_name: z.string().nullable().optional(),
    sample_time_hours: z.number().nullable().optional(),
    sample_ts_utc: z.string().nullable().optional(),
    sample_ts_raw: z.string().nullable().optional(),
    timezone: z.string().nullable().optional(),
    time_source: z.string().min(1).default('manual'),
    source_type: z.string().nullable().optional().default('manual'),
    phase_label: z.string().nullable().optional(),
    metadata: MetadataSchema.nullable().optional(),
  })
  .refine((data) => data.sample_time_hours != null || data.sample_ts_utc != null, {
    message: 'Provide sample_time_hours or sample_ts_utc',
    path: ['sample_time_hours'],
  });

export const SampleListResponseSchema = z.object({
  samples: z.array(SampleReadSchema),
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
  has_more: z.boolean(),
  next_cursor: UuidSchema.nullable().optional(),
});

/** `left` when the true value is below the stated bound (`< 10.04`), `right` when above it. */
export const CensoringSchema = z.enum(['left', 'right']);

export const AssayResultReadSchema = z.object({
  id: UuidSchema,
  sample_id: UuidSchema,
  run_id: UuidSchema,
  data_source_id: UuidSchema.nullable().optional(),
  measurement_type_id: UuidSchema,
  metric_code: z.string().min(1),
  metric_display_name: z.string().min(1),
  measurement_type_version: z.number().int().min(1).nullable().optional(),
  unit_id: UuidSchema.nullable().optional(),
  unit_symbol: z.string().nullable().optional(),
  canonical_unit_id: UuidSchema.nullable().optional(),
  canonical_unit_symbol: z.string().nullable().optional(),
  canonical_status: z.enum(['converted', 'no_canonical_unit', 'unconvertible', 'no_value']),
  measurement_id: UuidSchema.nullable().optional(),
  acquisition_id: UuidSchema.nullable(),
  acquisition_source_segment_id: UuidSchema.nullable(),
  observation_origin: ObservationOriginSchema.nullable(),
  descriptor: SeriesDescriptorSchema.nullable(),
  value_numeric: z.number().nullable().optional(),
  censoring: CensoringSchema.nullable().optional(),
  canonical_value_numeric: z.number().nullable().optional(),
  value_text: z.string().nullable().optional(),
  value_json: ValueJsonSchema.nullable().optional(),
  method: z.string().nullable().optional(),
  preparation: z.string().nullable().optional(),
  dilution_factor: z.number().nullable().optional(),
  quality: QualitySchema,
  validation_flags: z.array(MetadataSchema).nullable().optional(),
  metadata: MetadataSchema.nullable().optional(),
  created_at: DatetimeSchema,
  updated_at: DatetimeSchema,
});

export const AssayResultCreateRequestSchema = z
  .object({
    measurement_type_code: z.string().min(1),
    measurement_type_version: z.number().int().min(1).nullable().optional(),
    unit_id: UuidSchema.nullable().optional(),
    unit_symbol: z.string().min(1).nullable().optional(),
    value_numeric: z.number().nullable().optional(),
    value_text: z.string().nullable().optional(),
    value_json: ValueJsonSchema.nullable().optional(),
    method: z.string().nullable().optional(),
    preparation: z.string().nullable().optional(),
    dilution_factor: z.number().positive().nullable().optional(),
    quality: QualitySchema.default('good'),
    note: z.string().min(1).nullable().optional(),
    metadata: MetadataSchema.nullable().optional(),
  })
  .superRefine((data, ctx) => {
    const providedValues = [data.value_numeric, data.value_text, data.value_json].filter(
      (value) => value != null
    );
    if (providedValues.length !== 1) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'Exactly one value field must be provided',
        path: ['value_numeric'],
      });
    }
    if ((data.unit_id != null) === (data.unit_symbol != null)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'Provide exactly one of unit_id or unit_symbol',
        path: ['unit_symbol'],
      });
    }
  });

export const AssayResultListResponseSchema = z.object({
  assay_results: z.array(AssayResultReadSchema),
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
  has_more: z.boolean(),
  next_cursor: UuidSchema.nullable().optional(),
});

export const SampleReceiptSchema = commandReceiptSchema(
  ['sample.create', 'assay_result.create'],
  ['sample', 'assay_result']
);

export type Censoring = z.infer<typeof CensoringSchema>;
export type SampleRead = z.infer<typeof SampleReadSchema>;
export type SampleReceipt = z.infer<typeof SampleReceiptSchema>;
export type SampleCreateRequest = z.input<typeof SampleCreateRequestSchema>;
export type ParsedSampleCreateRequest = z.output<typeof SampleCreateRequestSchema>;
export type SampleListResponse = z.infer<typeof SampleListResponseSchema>;
export type AssayResultRead = z.infer<typeof AssayResultReadSchema>;
export type AssayResultCreateRequest = z.input<typeof AssayResultCreateRequestSchema>;
export type ParsedAssayResultCreateRequest = z.output<typeof AssayResultCreateRequestSchema>;
export type AssayResultListResponse = z.infer<typeof AssayResultListResponseSchema>;
