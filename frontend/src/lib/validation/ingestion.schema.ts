import { z } from 'zod';

export const IngestionJobListItemSchema = z.object({
  id: z.string().min(1),
  data_source_id: z.string().min(1),
  status: z.string().min(1),
  // Display-only strings are left unconstrained: no column behind them is CHECKed for
  // emptiness, and one empty value would reject the whole page rather than one row.
  current_step: z.string().nullable().optional(),
  created_at: z.string(),
  completed_at: z.string().nullable().optional(),
  run_id: z.string().min(1),
  run_name: z.string(),
  // Null whenever the job's data source has no uploaded file — a non-CSV source such as an
  // API or historian import, or a file cleared by the SET NULL foreign key.
  filename: z.string().nullable().optional(),
  file_size_bytes: z.number().int().nonnegative().nullable().optional(),
  // Curated measurements this job landed. Zero means the file produced nothing, which is
  // a different answer from null — no file to count against at all.
  row_count: z.number().int().nonnegative().nullable().optional(),
});

export const IngestionJobListResponseSchema = z.object({
  jobs: z.array(IngestionJobListItemSchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
  has_more: z.boolean(),
});

export type IngestionJobListItem = z.infer<typeof IngestionJobListItemSchema>;
export type IngestionJobListResponse = z.infer<typeof IngestionJobListResponseSchema>;
