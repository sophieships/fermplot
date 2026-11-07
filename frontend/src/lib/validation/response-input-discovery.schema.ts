import { RetainedRateContextSchema } from './experiment-responses.schema';
import { z } from 'zod';
import { RunStatusSchema } from './runs.schema';
import { CountSchema, DatetimeSchema, UuidSchema } from './common.schema';
import { RevisionSchema } from './experiments.schema';
import { MeasurementCategorySchema } from './metrics.schema';
import { NativeOriginSchema } from './series.schema';

export const ResponseInputStudySchema = z
  .object({
    experiment_id: UuidSchema,
    record_revision: RevisionSchema,
    context_revision: RevisionSchema,
  })
  .strict();
const ResponseInputRunSchema = z
  .object({
    id: UuidSchema,
    name: z.string().max(255),
    data_revision: RevisionSchema,
    status: RunStatusSchema,
    membership: z.enum(['home', 'reference']),
    reference_id: UuidSchema.nullable(),
    reference_label: z.string().max(120).nullable(),
  })
  .strict();
const ContextSchema = z
  .object({ study: ResponseInputStudySchema, run: ResponseInputRunSchema })
  .strict();
const page = {
  total: CountSchema,
  limit: z.number().int().min(1).max(200),
  offset: CountSchema,
  selection_mode: z.enum(['page', 'explicit']),
};
export const ResponseInputRunPageSchema = z
  .object({
    ...page,
    study: ResponseInputStudySchema,
    runs: z.array(ResponseInputRunSchema).max(200),
  })
  .strict();
const ResponseAcquisitionSchema = z
  .object({
    id: UuidSchema,
    run_id: UuidSchema,
    source_kind: z.enum(['timeseries', 'assay']),
    identity_status: z.enum(['recorded', 'legacy_proven']),
    native_origin: NativeOriginSchema,
    instrument_label: z.string().max(255).nullable(),
    channel_label: z.string().max(255).nullable(),
    technical_replicate_label: z.string().max(255).nullable(),
  })
  .strict();
export const ResponseAcquisitionPageSchema = z
  .object({
    ...page,
    context: ContextSchema,
    acquisitions: z.array(ResponseAcquisitionSchema).max(200),
  })
  .strict();
export const RunAcquisitionPageSchema = z
  .object({
    ...page,
    run_id: UuidSchema,
    acquisitions: z.array(ResponseAcquisitionSchema).max(200),
  })
  .strict();
const ResponseEventSchema = z
  .object({
    id: UuidSchema,
    event_type: z.string().max(50),
    event_ts_utc: DatetimeSchema.nullable(),
    time_source: z.string().max(20),
  })
  .strict();
export const ResponseEventPageSchema = z
  .object({ ...page, context: ContextSchema, events: z.array(ResponseEventSchema).max(200) })
  .strict();
const ResponsePhaseSchema = z
  .object({
    id: UuidSchema,
    phase_type: z.string().max(50),
    start_event_id: UuidSchema.nullable(),
    end_event_id: UuidSchema.nullable(),
    start_ts_utc: DatetimeSchema.nullable(),
    end_ts_utc: DatetimeSchema.nullable(),
    start_time_hours: z.number().finite().nullable(),
    end_time_hours: z.number().finite().nullable(),
  })
  .strict();
export const ResponsePhasePageSchema = z
  .object({ ...page, context: ContextSchema, phases: z.array(ResponsePhaseSchema).max(200) })
  .strict();
const SelectedMetricSchema = z
  .object({
    rate_choices: z.array(RetainedRateContextSchema).optional(),
    id: UuidSchema,
    code: z.string(),
    display_name: z.string(),
    measurement_category: MeasurementCategorySchema.nullable(),
    default_unit_id: UuidSchema.nullable(),
    method: z.string().nullable(),
    basis: z.string().nullable(),
    wavelength: z.number().finite().nullable(),
    assay_type: z.string().nullable(),
    is_timeseries: z.boolean(),
    is_active: z.boolean(),
    is_reviewed: z.boolean(),
    updated_at: DatetimeSchema,
  })
  .strict();
export const SelectedMetricsReadSchema = z
  .object({
    metrics: z.array(SelectedMetricSchema).min(1).max(12),
    catalogue_epoch: RevisionSchema,
  })
  .strict();
export type ResponseInputRun = z.infer<typeof ResponseInputRunSchema>;
export type ResponseInputRunPage = z.infer<typeof ResponseInputRunPageSchema>;
export type ResponseAcquisitionPage = z.infer<typeof ResponseAcquisitionPageSchema>;
export type RunAcquisitionPage = z.infer<typeof RunAcquisitionPageSchema>;
export type ResponseEventPage = z.infer<typeof ResponseEventPageSchema>;
export type ResponsePhasePage = z.infer<typeof ResponsePhasePageSchema>;
export type SelectedMetricsRead = z.infer<typeof SelectedMetricsReadSchema>;
