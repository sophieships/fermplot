import { z } from 'zod';
import {
  DelegatedResourceModeSchema,
  DelegatedRoleCeilingSchema,
  DelegatedScopeSchema,
} from './delegated-credentials.schema';

export const CAPABILITY_NAMES = [
  'planning',
  'responses',
  'artifacts',
  'reports',
  'agent_access',
  'screening',
] as const;
export type CapabilityName = (typeof CAPABILITY_NAMES)[number];

const CapabilityStateSchema = z
  .object({
    enabled: z.boolean(),
    operations: z.array(z.string().min(1)),
  })
  .strict();

export const DelegatedAuthoritySchema = z
  .object({
    fingerprint: z.string().regex(/^[0-9a-f]{16}$/),
    resource_mode: DelegatedResourceModeSchema,
    role_ceiling: DelegatedRoleCeilingSchema,
    scopes: z.array(DelegatedScopeSchema),
    run_count: z.number().int().nonnegative(),
    expires_at: z.string().datetime({ offset: true }),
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
    delegated: DelegatedAuthoritySchema.nullable(),
  })
  .strict();

export type DelegatedAuthority = z.infer<typeof DelegatedAuthoritySchema>;
export type SessionCapabilities = z.infer<typeof SessionCapabilitiesSchema>;
export type ResponseOperation =
  | 'responses.read'
  | 'responses.write'
  | 'responses.recompute'
  | 'response_jobs.read'
  | 'response_jobs.cancel';
export type ArtifactOperation =
  | 'artifacts.read'
  | 'artifacts.preview'
  | 'artifacts.create'
  | 'artifacts.version'
  | 'artifacts.refresh'
  | 'artifacts.archive'
  | 'artifacts.cancel_materialization'
  | 'boards.read'
  | 'boards.create'
  | 'boards.update'
  | 'boards.archive'
  | 'templates.read'
  | 'templates.preview'
  | 'templates.instantiate';
export type ScreeningOperation =
  | 'screening.imports.read'
  | 'screening.imports.preview'
  | 'screening.imports.commit';
export type SessionOperation =
  | 'reports.read'
  | 'reports.publish'
  | PlanningOperation
  | ResponseOperation
  | ArtifactOperation
  | ScreeningOperation;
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
