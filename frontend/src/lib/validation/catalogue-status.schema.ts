import { z } from 'zod';

export const CatalogueStatusSchema = z.object({
  stale: z.boolean(),
});

export type CatalogueStatus = z.infer<typeof CatalogueStatusSchema>;
