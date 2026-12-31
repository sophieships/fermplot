import { z } from 'zod';
import { CountSchema, DatetimeSchema, UuidSchema } from './common.schema';

export const SERIES_REPRESENTATION = 'acquisition-v1' as const;
export const SeriesRepresentationSchema = z.literal(SERIES_REPRESENTATION);
export const SeriesIdSchema = z.string().regex(/^acquisition-v1:[0-9a-f]{64}$/);
export const EventKindCodeSchema = z.string().min(1).max(120);
export const EVENT_ORDINALS = [
  'first',
  'second',
  'third',
  'fourth',
  'fifth',
  'sixth',
  'seventh',
  'eighth',
  'ninth',
  'tenth',
] as const;
export const EventOccurrenceSchema = z.union([
  z.enum([...EVENT_ORDINALS, 'last']),
  z.number().int().min(11).max(999_999_999),
]);
export type EventOccurrence = z.infer<typeof EventOccurrenceSchema>;

const NativeOriginSchema = z.discriminatedUnion('kind', [
  z.object({ schema_version: z.literal(1), kind: z.literal('absolute_utc') }),
  z.object({
    schema_version: z.literal(1),
    kind: z.literal('source_relative'),
    data_source_id: UuidSchema,
  }),
  z.object({ schema_version: z.literal(1), kind: z.literal('sample_collection') }),
  z
    .object({
      schema_version: z.literal(1),
      kind: z.literal('manual_entry'),
      entry_id: UuidSchema.nullish(),
      assay_set: z.object({ measurement_type_id: UuidSchema, method: z.string() }).nullish(),
    })
    .refine(({ entry_id, assay_set }) => (entry_id == null) !== (assay_set == null)),
]);

export const ObservationOriginSchema = z.discriminatedUnion('kind', [
  z.object({
    kind: z.literal('source_cell'),
    data_source_id: UuidSchema,
    row_index: CountSchema,
    cell: z.string().nullish(),
    column_name: z.string().min(1),
  }),
  z.object({
    kind: z.literal('assay_result'),
    data_source_id: UuidSchema,
    sample_id: UuidSchema,
    measurement_type_id: UuidSchema,
    aliquot: z.string().min(1).max(255).nullish(),
    injection: z.string().min(1).max(255).nullish(),
    repeat_ordinal: z.number().int().min(1).max(2_147_483_647).nullish(),
  }),
  z.object({ kind: z.literal('manual_entry'), entry_id: UuidSchema }),
]);

export const AcquisitionReadSchema = z.object({
  id: UuidSchema,
  run_id: UuidSchema,
  source_kind: z.enum(['timeseries', 'assay']),
  identity_status: z.literal('recorded'),
  native_origin: NativeOriginSchema,
  instrument_label: z.string().nullable(),
  channel_label: z.string().nullable(),
  technical_replicate_label: z.string().nullable(),
});

export const SeriesFrameSchema = z.enum(['anchor_relative', 'run_relative', 'absolute']);

export const SeriesViewSchema = z
  .object({
    frame: SeriesFrameSchema,
    run_origin_ts_utc: DatetimeSchema.nullable(),
    run_origin_kind: z.string().nullable(),
    anchor_event_id: UuidSchema.nullable(),
    anchor_event_type: z.string().nullable(),
    anchor_ts_utc: DatetimeSchema.nullable(),
  })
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

export const SeriesDescriptorSchema = z.object({
  acquisition: AcquisitionReadSchema,
  metric_id: UuidSchema,
  metric_version: z.number().int().nullable(),
  unit_id: UuidSchema.nullable(),
  unit_symbol: z.string().nullable(),
  method: z.string().nullable(),
  basis: z.string().nullable(),
  catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
  view: SeriesViewSchema,
});

export type SeriesFrame = z.infer<typeof SeriesFrameSchema>;
export type ObservationOrigin = z.infer<typeof ObservationOriginSchema>;
export type SeriesDescriptor = z.infer<typeof SeriesDescriptorSchema>;
