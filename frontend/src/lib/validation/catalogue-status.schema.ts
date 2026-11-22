import { z } from 'zod';

export const CatalogueStatusSchema = z.object({
  stale: z.boolean(),
});
