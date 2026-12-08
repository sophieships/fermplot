import { z } from 'zod';
import { DatetimeSchema, QualitySchema, UuidSchema } from './common.schema';

const MetadataSchema = z.record(z.string(), z.unknown());
const ValueJsonSchema = z.union([MetadataSchema, z.array(z.unknown())]);

export const WithdrawalKindSchema = z.enum([
  'analytical_sample',
  'partial_harvest',
  'final_harvest',
]);

export const SampleCreateRequestSchema = z
  .object({
    sample_code: z.string().min(1),
    sample_name: z.string().nullable().optional(),
    sample_time_hours: z.number().nullable().optional(),
    sample_ts_utc: DatetimeSchema.nullable().optional(),
    sample_ts_raw: z.string().nullable().optional(),
    timezone: z.string().nullable().optional(),
    time_source: z.string().min(1).default('manual'),
    source_type: z.string().nullable().optional().default('manual'),
    phase_label: z.string().nullable().optional(),
    volume_ml: z.number().positive().nullable().optional(),
    withdrawal_kind: WithdrawalKindSchema.nullish(),
    metadata: MetadataSchema.nullable().optional(),
  })
  .refine((data) => data.sample_time_hours != null || data.sample_ts_utc != null, {
    message: 'Provide sample_time_hours or sample_ts_utc',
    path: ['sample_time_hours'],
  });

export const AssayResultCreateRequestSchema = z
  .object({
    measurement_type_code: z.string().min(1),
    unit_id: UuidSchema.nullable().optional(),
    unit_symbol: z.string().min(1).nullable().optional(),
    value_numeric: z.number().nullable().optional(),
    value_text: z.string().nullable().optional(),
    value_json: ValueJsonSchema.nullable().optional(),
    method: z.string().nullable().optional(),
    add_repeat: z.boolean().optional(),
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

export type SampleCreateRequest = z.input<typeof SampleCreateRequestSchema>;
export type ParsedSampleCreateRequest = z.output<typeof SampleCreateRequestSchema>;
export type AssayResultCreateRequest = z.input<typeof AssayResultCreateRequestSchema>;
export type ParsedAssayResultCreateRequest = z.output<typeof AssayResultCreateRequestSchema>;
