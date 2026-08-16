import { z } from 'zod';

export const IngestionJobListItemSchema = z.object({
  id: z.string().min(1),
  data_source_id: z.string().min(1),
  status: z.string().min(1),
  current_step: z.string().min(1).nullable().optional(),
  created_at: z.string(),
  completed_at: z.string().nullable().optional(),
  run_id: z.string().min(1),
  run_name: z.string().min(1),
  // Null once the uploaded file behind the job is gone (backend/app/schemas/ingestion.py).
  filename: z.string().min(1).nullable().optional(),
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
