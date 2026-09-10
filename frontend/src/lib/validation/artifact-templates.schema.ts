import { z } from 'zod';
import { DatetimeSchema, UuidSchema } from './common.schema';
import { DigestSchema } from './prepared-study.schema';
import { ArtifactKindNameSchema, TITLE_MAX } from './artifacts.schema';
import { BoardModeSchema } from './boards.schema';
import { SELECTION_MAX_RUNS, SERIES_RUN_LIMIT } from './scientific-queries.schema';

/**
 * Mirrors `backend/app/schemas/artifact_templates.py`. A template is code-owned and
 * carries no concrete run, study or response identity; every identity is a bound slot.
 */
export const NARRATIVE_TEXT_MAX = 2000;

export const TemplateSlotTypeSchema = z.enum([
  'run_ids',
  'acquisition_ids',
  'metric_id',
  'experiment_id',
  'response_id',
  'title',
  'text',
]);

const TemplateSlotReadSchema = z
  .object({
    name: z.string(),
    slot_type: TemplateSlotTypeSchema,
    required: z.boolean(),
    minimum: z.number().int().nullable(),
    maximum: z.number().int().nullable(),
  })
  .strict();

const TemplateItemReadSchema = z
  .object({
    item_key: z.string(),
    kind: ArtifactKindNameSchema,
    position: z.number().int().positive(),
    title: z.string(),
    cites: z.array(z.string()),
  })
  .strict();

export const TemplateReadSchema = z
  .object({
    key: z.string(),
    version: z.number().int().positive(),
    hash: DigestSchema,
    title: z.string(),
    description: z.string(),
    mode: BoardModeSchema,
    slots: z.array(TemplateSlotReadSchema),
    items: z.array(TemplateItemReadSchema),
  })
  .strict();

export const TemplatesReadSchema = z
  .object({ schema_version: z.literal(1), templates: z.array(TemplateReadSchema) })
  .strict();

export const TemplateBindingsSchema = z
  .object({
    run_ids: z.array(UuidSchema).min(1).max(SERIES_RUN_LIMIT).nullable().default(null),
    acquisition_ids: z.array(UuidSchema).min(1).max(SELECTION_MAX_RUNS).nullable().default(null),
    metric_id: UuidSchema.nullable().default(null),
    experiment_id: UuidSchema.nullable().default(null),
    response_id: UuidSchema.nullable().default(null),
    title: z.string().min(1).max(TITLE_MAX).nullable().default(null),
    narrative: z.string().min(1).max(NARRATIVE_TEXT_MAX).nullable().default(null),
  })
  .strict();

const TemplatePreviewItemSchema = z
  .object({
    item_key: z.string(),
    kind: ArtifactKindNameSchema,
    title: z.string(),
    payload: z.record(z.unknown()).nullable(),
    payload_bytes: z.number().int().positive(),
    definition_hash: DigestSchema.nullable().default(null),
    input_vector_hash: DigestSchema.nullable().default(null),
    warnings: z.array(z.record(z.unknown())),
    cites: z.array(z.string()),
  })
  .strict();

export const TemplatePreviewReadSchema = z
  .object({
    schema_version: z.literal(1),
    key: z.string(),
    version: z.number().int().positive(),
    hash: DigestSchema,
    mode: BoardModeSchema,
    items: z.array(TemplatePreviewItemSchema),
    total_payload_bytes: z.number().int().positive(),
    total_retained_points: z.number().int().min(0),
    total_discovered_series: z.number().int().min(0),
    renderer_profile: z.string().min(1),
    renderer_build: z.string().min(1),
    captured_at: DatetimeSchema,
  })
  .strict();

export type TemplateSlotType = z.infer<typeof TemplateSlotTypeSchema>;
export type TemplateSlotRead = z.infer<typeof TemplateSlotReadSchema>;
export type TemplateItemRead = z.infer<typeof TemplateItemReadSchema>;
export type TemplateRead = z.infer<typeof TemplateReadSchema>;
export type TemplatesRead = z.infer<typeof TemplatesReadSchema>;
export type TemplateBindings = z.infer<typeof TemplateBindingsSchema>;
export type TemplatePreviewItem = z.infer<typeof TemplatePreviewItemSchema>;
export type TemplatePreviewRead = z.infer<typeof TemplatePreviewReadSchema>;
