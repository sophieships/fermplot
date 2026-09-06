import { z } from 'zod';
import { DatetimeSchema } from './common.schema';

export const SERIES_REPRESENTATION = 'acquisition-v1' as const;
export const SeriesRepresentationSchema = z.literal(SERIES_REPRESENTATION);
export const SeriesIdSchema = z.string().regex(/^acquisition-v1:[0-9a-f]{64}$/);

export const NativeOriginSchema = z.discriminatedUnion('kind', [
  z.object({ schema_version: z.literal(1), kind: z.literal('absolute_utc') }).strict(),
  z
    .object({
      schema_version: z.literal(1),
      kind: z.literal('source_relative'),
      data_source_id: z.string().uuid(),
    })
    .strict(),
  z.object({ schema_version: z.literal(1), kind: z.literal('sample_collection') }).strict(),
  z
    .object({
      schema_version: z.literal(1),
      kind: z.literal('manual_entry'),
      entry_id: z.string().uuid(),
    })
    .strict(),
]);

export const ObservationOriginSchema = z.discriminatedUnion('kind', [
  z
    .object({
      kind: z.literal('source_cell'),
      data_source_id: z.string().uuid(),
      row_index: z.number().int().nonnegative(),
      column_name: z.string().min(1),
    })
    .strict(),
  z
    .object({
      kind: z.literal('assay_result'),
      data_source_id: z.string().uuid(),
      sample_id: z.string().uuid(),
      measurement_type_id: z.string().uuid(),
    })
    .strict(),
  z.object({ kind: z.literal('manual_entry'), entry_id: z.string().uuid() }).strict(),
]);

export const AcquisitionReadSchema = z
  .object({
    id: z.string().uuid(),
    run_id: z.string().uuid(),
    source_kind: z.enum(['timeseries', 'assay']),
    identity_status: z.enum(['recorded', 'legacy_proven']),
    native_origin: NativeOriginSchema,
    instrument_label: z.string().nullable(),
    channel_label: z.string().nullable(),
    technical_replicate_label: z.string().nullable(),
  })
  .strict();

export const SeriesFrameSchema = z.enum(['anchor_relative', 'run_relative', 'absolute']);

export const SeriesViewSchema = z
  .object({
    frame: SeriesFrameSchema,
    run_origin_ts_utc: DatetimeSchema.nullable(),
    run_origin_kind: z.string().nullable(),
    anchor_event_id: z.string().uuid().nullable(),
    anchor_event_type: z.string().nullable(),
    anchor_ts_utc: DatetimeSchema.nullable(),
  })
  .strict()
  .superRefine((view, ctx) => {
    const anchor = [view.anchor_event_id, view.anchor_event_type, view.anchor_ts_utc];
    if (
      view.frame === 'anchor_relative'
        ? anchor.some((value) => value === null)
        : anchor.some((value) => value !== null)
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['anchor_event_id'],
        message: 'Only an anchor-relative view carries a complete anchor transform.',
      });
    }
  });

export const SeriesDescriptorSchema = z
  .object({
    acquisition: AcquisitionReadSchema,
    metric_id: z.string().uuid(),
    metric_version: z.number().int().nullable(),
    unit_id: z.string().uuid().nullable(),
    unit_symbol: z.string().nullable(),
    method: z.string().nullable(),
    basis: z.string().nullable(),
    catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
    view: SeriesViewSchema,
  })
  .strict();

export type SeriesFrame = z.infer<typeof SeriesFrameSchema>;
export type NativeOrigin = z.infer<typeof NativeOriginSchema>;
export type ObservationOrigin = z.infer<typeof ObservationOriginSchema>;
export type AcquisitionRead = z.infer<typeof AcquisitionReadSchema>;
export type SeriesView = z.infer<typeof SeriesViewSchema>;
export type SeriesDescriptor = z.infer<typeof SeriesDescriptorSchema>;
