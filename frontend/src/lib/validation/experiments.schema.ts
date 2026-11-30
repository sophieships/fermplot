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
