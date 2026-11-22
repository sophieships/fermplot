import { z } from 'zod';
import { CountSchema, PageSchema, UuidSchema } from './common.schema';

export const RevisionSchema = z.string().regex(/^(0|[1-9][0-9]*)$/);
export const ExperimentStatusFilterSchema = z.enum([
  'planned',
  'active',
  'completed',
  'archived',
  'legacy',
]);
export const LegacyTargetStatusSchema = ExperimentStatusFilterSchema.exclude(['legacy']);
export const ArchivedFromStatusSchema = ExperimentStatusFilterSchema.extract([
  'planned',
  'active',
  'completed',
]);
export const ExperimentTypeSchema = z.enum([
  'process_development',
  'optimization',
  'characterization',
  'comparison',
  'other',
]);
const ExperimentSchema = z.object({
  id: UuidSchema,
  name: z.string(),
  description: z.string().nullable().optional(),
  status: ExperimentStatusFilterSchema,
  editable: z.boolean(),
  run_count: CountSchema,
  created_at: z.string(),
  updated_at: z.string(),
  objective: z.string().nullable(),
  experiment_type: z.union([ExperimentTypeSchema, z.literal('unknown')]),
  program: z.string().nullable(),
  legacy_status: z.string().nullable(),
  owner_membership_id: UuidSchema.nullable(),
  predecessor_id: UuidSchema.nullable(),
  record_revision: RevisionSchema,
  context_revision: RevisionSchema,
  planned_unit_count: CountSchema,
  bound_unit_count: CountSchema,
  started_at: z.string().datetime({ offset: true }).nullable(),
  completed_at: z.string().datetime({ offset: true }).nullable(),
  archived_at: z.string().datetime({ offset: true }).nullable(),
  archived_from_status: ArchivedFromStatusSchema.nullable(),
});
export const ExperimentDetailSchema = ExperimentSchema.extend({
  owner: z
    .object({
      membership_id: UuidSchema,
      display_name: z.string(),
      is_active: z.boolean(),
    })
    .nullable(),
  predecessor: z
    .object({
      id: UuidSchema,
      name: z.string(),
      status: ExperimentStatusFilterSchema,
    })
    .nullable(),
});
export const ExperimentListResponseSchema = PageSchema.extend({
  experiments: z.array(ExperimentSchema),
});
export const ExperimentOwnersSchema = PageSchema.extend({
  owners: z.array(
    z.object({
      membership_id: UuidSchema,
      display_name: z.string(),
      is_active: z.literal(true),
    })
  ),
});
export const ExperimentFacetsSchema = PageSchema.extend({
  programs: z.array(z.string()),
});
export const ExperimentReceiptSchema = z.object({
  receipt_id: UuidSchema,
  operation: z.enum([
    'experiment.create',
    'experiment.update',
    'experiment.factors.edit',
    'experiment.units.edit',
    'experiment.conditions.edit',
    'experiment.runs.bind',
    'experiment.runs.unassign',
    'experiment.start',
    'experiment.complete',
    'experiment.reopen',
    'experiment.archive',
    'experiment.restore',
    'experiment.classify_legacy',
    'experiment.references.add',
    'experiment.references.remove',
    'experiment.duplicate',
    'experiment.responses.write',
  ]),
  idempotency_key: z.string(),
  status_code: z.number().int(),
  committed_at: z.string(),
  result: z.object({
    kind: z.literal('experiment'),
    id: UuidSchema,
    record_revision: RevisionSchema,
    context_revision: RevisionSchema,
  }),
});
export const ExperimentActivitySchema = PageSchema.extend({
  changes: z.array(
    z.object({
      id: UuidSchema,
      sequence: RevisionSchema,
      operation: z.string(),
      actor: z.string(),
      actor_principal_id: UuidSchema.nullable(),
      reason: z.string().nullable(),
      request_id: z.string().nullable(),
      receipt_id: UuidSchema.nullable(),
      delegated_credential: z.object({ id: UuidSchema, name: z.string() }).nullable(),
      record_revision: RevisionSchema,
      context_revision: RevisionSchema,
      changed_fields: z.array(z.string()),
      before: z.record(z.string(), z.unknown()).nullable(),
      after: z.record(z.string(), z.unknown()),
      digest: z.string(),
      created_at: z.string(),
    })
  ),
});
const OptionalText = (max: number) =>
  z
    .string()
    .trim()
    .max(max)
    .transform((value) => value || null)
    .nullable();
export const ExperimentCreateSchema = z
  .object({
    name: z.string().trim().min(1).max(255),
    objective: OptionalText(10000),
    description: OptionalText(10000),
    experiment_type: ExperimentTypeSchema,
    program: OptionalText(120),
    owner_membership_id: UuidSchema.nullable(),
    predecessor_id: UuidSchema.nullable(),
  })
  .strict();
export type Experiment = z.infer<typeof ExperimentSchema>;
export type ExperimentDetail = z.infer<typeof ExperimentDetailSchema>;
export type ExperimentCreate = z.infer<typeof ExperimentCreateSchema>;
export type ExperimentStatusFilter = z.infer<typeof ExperimentStatusFilterSchema>;
export type ExperimentListResponse = z.infer<typeof ExperimentListResponseSchema>;

export type ExperimentReceipt = z.infer<typeof ExperimentReceiptSchema>;
