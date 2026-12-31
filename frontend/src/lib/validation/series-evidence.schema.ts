import { z } from 'zod';
import { DatetimeSchema, DigestSchema, UuidSchema } from './common.schema';
import { EventOccurrenceSchema, SeriesDescriptorSchema } from './series.schema';

export const EventAlignmentSchema = z
  .object({
    rule: z.enum(['earliest_timed_event', 'event_kind_occurrence']),
    event_kind: z.string().nullish(),
    occurrence: EventOccurrenceSchema.nullish(),
    label: z.string().nullish(),
    anchors: z.array(
      z
        .object({
          run_id: UuidSchema,
          event_type: z.string(),
          status: z.enum(['found', 'missing', 'missing_timestamp']),
          event_id: UuidSchema.nullable(),
          event_ts_utc: DatetimeSchema.nullable(),
          label: z.string().nullish(),
        })
        .strict()
    ),
  })
  .strict();

export const RunComparisonMissingSeriesSchema = z.object({
  descriptor: SeriesDescriptorSchema.nullable(),
  run_id: UuidSchema,
  variable_name: z.string().min(1),
  reason: z.enum([
    'no_numeric_measurements',
    'missing_anchor',
    'missing_absolute_timestamps',
    'missing_relative_time',
    'ineligible_observations',
  ]),
});

export const RunEventSummarySchema = z.object({
  id: z.string().min(1),
  event_type: z.string().min(1),
  event_ts_utc: z.string().nullable().optional(),
  time_source: z.string().min(1),
  description: z.string().nullable().optional(),
  created_at: z.string(),
  created_by: z.string().min(1).nullable().optional(),
});

/**
 * One retained source the saved series was parsed from. Only source-backed observations
 * pin a source; a manually entered point carries its `manual_entry` origin instead.
 */
export const SourceEvidenceSchema = z
  .object({ data_source_id: UuidSchema, sha256: DigestSchema })
  .strict();
