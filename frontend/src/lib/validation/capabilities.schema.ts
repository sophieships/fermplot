import { z } from 'zod';

const CapabilityStateSchema = z
  .object({
    enabled: z.boolean(),
    operations: z.array(z.string().min(1)),
  })
  .strict();

export const SessionCapabilitiesSchema = z
  .object({
    schema_version: z.literal(1),
    schema_digest: z.string().regex(/^[0-9a-f]{64}$/),
    workspace_id: z.string().uuid().nullable(),
    context_required: z.boolean(),
    capabilities: z
      .object({
        planning: CapabilityStateSchema,
        responses: CapabilityStateSchema,
        artifacts: CapabilityStateSchema,
        reports: CapabilityStateSchema,
        agent_access: CapabilityStateSchema,
        screening: CapabilityStateSchema,
      })
      .strict(),
    limits: z.record(z.number().int().nonnegative()),
  })
  .strict();

export type SessionCapabilities = z.infer<typeof SessionCapabilitiesSchema>;
export type ResponseOperation =
  | 'responses.read'
  | 'responses.write'
  | 'responses.recompute'
  | 'response_jobs.read'
  | 'response_jobs.cancel';
export type SessionOperation = PlanningOperation | ResponseOperation;
export type PlanningOperation =
  | 'experiments.read'
  | 'experiments.upload_destination'
  | 'experiments.export'
  | 'experiments.create'
  | 'experiments.duplicate'
  | 'experiments.update'
  | 'experiments.design.write'
  | 'experiments.bind'
  | 'experiments.unassign'
  | 'experiments.move'
  | 'experiments.reference.write'
  | 'experiments.start'
  | 'experiments.complete'
  | 'experiments.reopen'
  | 'experiments.archive'
  | 'experiments.restore'
  | 'experiments.classify_legacy';
