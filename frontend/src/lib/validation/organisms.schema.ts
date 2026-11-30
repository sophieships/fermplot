import { z } from 'zod';
import { PageSchema } from './common.schema';

export const OrganismCodeSchema = z
  .string()
  .regex(/^[a-z][a-z0-9_]*$/)
  .max(50);

const OrganismSchema = z.object({
  code: OrganismCodeSchema,
  scientific_name: z.string().min(1).max(200),
  ncbi_taxonomy_id: z.number().int().positive(),
  is_active: z.boolean(),
  created_at: z.string(),
  updated_at: z.string(),
});

export const OrganismListResponseSchema = PageSchema.extend({
  organisms: z.array(OrganismSchema),
});

export type Organism = z.infer<typeof OrganismSchema>;
export type OrganismListResponse = z.infer<typeof OrganismListResponseSchema>;
