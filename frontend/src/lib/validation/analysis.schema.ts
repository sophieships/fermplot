import { z } from 'zod';

/**
 * The subset of `AnalysisRunRead` list consumers use, so `AnalysisRunRead` need not be
 * retyped here. Note the endpoint still serializes and sends the nested `results` tree;
 * Zod only drops it on arrival.
 */
export const AnalysisRunListItemSchema = z.object({
  id: z.string().min(1),
  uploaded_file_id: z.string().min(1).nullable().optional(),
  run_id: z.string().min(1).nullable().optional(),
  analysis_type: z.string().min(1),
  // NOT NULL on analysis_runs and always written from the method enum, so it is neither
  // absent nor empty even though it is only ever displayed.
  method_version: z.string().min(1),
  // Objects, but with their keys left open: consumers only count the entries, and a
  // warning gaining a field should not reject the whole page.
  warnings: z.array(z.record(z.string(), z.unknown())).nullable().optional(),
  status: z.string().min(1),
  created_at: z.string(),
  // Unconstrained: display-only, and no CHECK keeps the column from holding an empty string.
  created_by: z.string().nullable().optional(),
});

export const AnalysisRunListResponseSchema = z.object({
  analysis_runs: z.array(AnalysisRunListItemSchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
  has_more: z.boolean(),
});

export type AnalysisRunListItem = z.infer<typeof AnalysisRunListItemSchema>;
export type AnalysisRunListResponse = z.infer<typeof AnalysisRunListResponseSchema>;
