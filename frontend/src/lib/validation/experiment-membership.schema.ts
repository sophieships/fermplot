import { z } from 'zod';
import { UuidSchema } from './common.schema';
import {
  SampleRoleSchema,
  DesignRoleSchema,
  ReplicateKindSchema,
} from './experiment-design.schema';

const OptionalLabelSchema = z.string().trim().max(120).nullable().optional();
export const BoundUnitCreateSchema = z
  .object({
    label: OptionalLabelSchema,
    position: z.number().int().min(1).max(2147483647).optional(),
    sample_role: SampleRoleSchema,
    design_role: DesignRoleSchema,
    replicate_kind: ReplicateKindSchema,
    block_label: OptionalLabelSchema,
    replicate_group: OptionalLabelSchema,
    placement: OptionalLabelSchema,
    note: z.string().trim().max(10000).nullable().optional(),
  })
  .strict();
export const ExecutionBindingSchema = z.union([
  z.object({ run_id: UuidSchema, unit_id: UuidSchema }).strict(),
  z.object({ run_id: UuidSchema, unit: BoundUnitCreateSchema }).strict(),
]);
export const ExecutionBindingBatchSchema = z
  .object({ bindings: z.array(ExecutionBindingSchema).min(1).max(500) })
  .strict()
  .superRefine((body, context) => {
    const runs = new Set<string>(),
      units = new Set<string>();
    body.bindings.forEach((binding, index) => {
      if (runs.has(binding.run_id))
        context.addIssue({
          code: 'custom',
          path: ['bindings', index, 'run_id'],
          message: 'Choose each run only once.',
        });
      runs.add(binding.run_id);
      if ('unit_id' in binding) {
        if (units.has(binding.unit_id))
          context.addIssue({
            code: 'custom',
            path: ['bindings', index, 'unit_id'],
            message: 'Choose each planned unit only once.',
          });
        units.add(binding.unit_id);
      }
    });
  });
export const ExecutionUnassignSchema = z
  .object({
    reason: z.string().trim().min(1, 'Explain why this run is being unassigned.').max(2000),
  })
  .strict();
export type BoundUnitCreate = z.infer<typeof BoundUnitCreateSchema>;
export type ExecutionBindingBatch = z.infer<typeof ExecutionBindingBatchSchema>;
export type ExecutionUnassign = z.infer<typeof ExecutionUnassignSchema>;
