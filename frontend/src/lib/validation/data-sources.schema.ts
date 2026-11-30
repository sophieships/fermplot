import { z } from 'zod';
import { CountSchema, commandReceiptSchema, DatetimeSchema, UuidSchema } from './common.schema';
import { SourceProfileReferenceSchema } from './source-profiles.schema';

const ClockAlignmentSchema = z.object({
  kind: z.literal('run_zero'),
  actor_name: z.string(),
  declared_at: DatetimeSchema,
});

const RunDataSourceSchema = z.object({
  id: UuidSchema,
  source_type: z.string(),
  source_kind: z.string(),
  source_name: z.string().nullable(),
  filename: z.string().nullable(),
  created_at: DatetimeSchema,
  origin_provenance: z.literal('relative_frame').nullable(),
  clock_alignment: ClockAlignmentSchema.nullable(),
  source_profile: SourceProfileReferenceSchema.nullable(),
});

export const RunDataSourceListResponseSchema = z.object({
  run_id: UuidSchema,
  data_sources: z.array(RunDataSourceSchema),
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
});

export const DataSourceReceiptSchema = commandReceiptSchema(
  ['data_source.clock_alignment.declare', 'data_source.clock_alignment.withdraw'],
  ['data_source']
);

export type RunDataSource = z.infer<typeof RunDataSourceSchema>;
export type RunDataSourceListResponse = z.infer<typeof RunDataSourceListResponseSchema>;
export type DataSourceReceipt = z.infer<typeof DataSourceReceiptSchema>;
