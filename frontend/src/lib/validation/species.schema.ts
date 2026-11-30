import { z } from 'zod';
import { CountSchema } from './common.schema';

const SpeciesPartSchema = z.object({
  species: z.string(),
  moles: z.number().positive(),
  grams_per_gram: z.number(),
});

const SpeciesSchema = z.object({
  code: z.string(),
  name: z.string(),
  formula: z.string().nullable(),
  formula_kind: z.enum(['molecular', 'empirical']).nullable(),
  charge: z.number().int(),
  ash_fraction: z.number().nullable(),
  carbon_fraction: z.number().nullable(),
  nitrogen_fraction: z.number().nullable(),
  fraction_source: z.string().nullable(),
  alternative_names: z.array(z.string()),
  inchikey: z.string().nullable(),
  pubchem_cid: z.number().int().nullable(),
  used_by_cells: z.enum(['yes', 'no', 'not_known']),
  gives: z.array(SpeciesPartSchema),
  molar_mass: z.number().nullable(),
  degree_of_reduction: z.number().nullable(),
  version: z.number().int().positive(),
  created_at: z.string(),
  updated_at: z.string(),
});

export const SpeciesListResponseSchema = z.object({
  species: z.array(SpeciesSchema),
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
});

export type Species = z.infer<typeof SpeciesSchema>;
export type SpeciesListResponse = z.infer<typeof SpeciesListResponseSchema>;
