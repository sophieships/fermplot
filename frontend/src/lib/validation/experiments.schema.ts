import { z } from 'zod';
import type { components } from '@/lib/api/generated/openapi';
import { DatetimeSchema, UuidSchema } from './common.schema';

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
export const ExperimentLifecycleTimestampsSchema = z.looseObject({
  started_at: DatetimeSchema.nullable(),
  completed_at: DatetimeSchema.nullable(),
  archived_at: DatetimeSchema.nullable(),
});
export const ExperimentListTimestampsSchema = z.looseObject({
  experiments: z.array(ExperimentLifecycleTimestampsSchema),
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
export type Experiment = components['schemas']['ExperimentRead'];
export type ExperimentDetail = components['schemas']['ExperimentDetail'];
export type ExperimentCreate = z.infer<typeof ExperimentCreateSchema>;
export type ExperimentStatusFilter = z.infer<typeof ExperimentStatusFilterSchema>;
export type ExperimentListResponse = components['schemas']['ExperimentListResponse'];

export type ExperimentReceipt = components['schemas']['CommandReceiptRead'];

export function isKnownExperimentStatus(status: string): boolean {
  return ExperimentStatusFilterSchema.safeParse(status).success;
}

export function isExperimentEditable(
  experiment: Pick<Experiment, 'status' | 'editable'> | undefined
): boolean {
  return (
    experiment?.editable === true &&
    (experiment.status === 'planned' || experiment.status === 'active')
  );
}
