import { z } from 'zod';
import { CountSchema, UuidSchema } from './common.schema';
import {
  DelegatedResourceModeSchema,
  DelegatedRoleCeilingSchema,
  DelegatedScopeSchema,
} from './delegated-credentials.schema';

export type CapabilityName =
  | 'planning'
  | 'responses'
  | 'artifacts'
  | 'reports'
  | 'agent_access'
  | 'screening';

const CapabilityStateSchema = z
  .object({
    enabled: z.boolean(),
    operations: z.array(z.string().min(1)),
  })
  .strict();

const DelegatedAuthoritySchema = z
  .object({
    fingerprint: z.string().regex(/^[0-9a-f]{16}$/),
    resource_mode: DelegatedResourceModeSchema,
    role_ceiling: DelegatedRoleCeilingSchema,
    scopes: z.array(DelegatedScopeSchema),
    run_count: CountSchema,
    expires_at: z.string().datetime({ offset: true }),
    operations: z.array(z.string().min(1)),
  })
  .strict();

export const SessionCapabilitiesSchema = z
  .object({
    schema_version: z.literal(1),
    schema_digest: z.string().regex(/^[0-9a-f]{64}$/),
    workspace_id: UuidSchema.nullable(),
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
    limits: z.record(z.string(), CountSchema),
    delegated: DelegatedAuthoritySchema.nullable(),
  })
  .strict();

export type SessionCapabilities = z.infer<typeof SessionCapabilitiesSchema>;
type ResponseOperation =
  | 'responses.read'
  | 'responses.write'
  | 'responses.recompute'
  | 'response_jobs.read'
  | 'response_jobs.cancel';
type ArtifactOperation =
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
type ScreeningOperation =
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
