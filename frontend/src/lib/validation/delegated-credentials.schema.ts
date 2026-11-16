import { z } from 'zod';
import { DatetimeSchema, UuidSchema } from './common.schema';

export const DELEGATED_SCOPES = [
  'data:read',
  'experiments:read',
  'experiments:draft',
  'artifacts:read',
  'artifacts:draft',
  'templates:read',
] as const;
export const DELEGATED_RESOURCE_MODES = ['workspace', 'runs'] as const;
export const DELEGATED_ROLE_CEILINGS = ['viewer', 'technician', 'scientist'] as const;

export const DEFAULT_TTL_DAYS = 30;
export const MAXIMUM_TTL_DAYS = 90;
export const MAXIMUM_ACTIVE_CREDENTIALS = 20;
const FIXED_RUN_MIN = 1;
export const FIXED_RUN_MAX = 12;

export const DelegatedScopeSchema = z.enum(DELEGATED_SCOPES);
export const DelegatedResourceModeSchema = z.enum(DELEGATED_RESOURCE_MODES);
export const DelegatedRoleCeilingSchema = z.enum(DELEGATED_ROLE_CEILINGS);
const DelegatedStatusSchema = z.enum(['active', 'expired', 'revoked']);

export const DelegatedCredentialSummarySchema = z
  .object({
    id: UuidSchema,
    name: z.string().min(1).max(120),
    fingerprint: z.string().regex(/^[0-9a-f]{16}$/),
    workspace_id: UuidSchema,
    role_ceiling: DelegatedRoleCeilingSchema,
    resource_mode: DelegatedResourceModeSchema,
    scopes: z.array(DelegatedScopeSchema),
    run_ids: z.array(UuidSchema),
    includes_future_study_runs: z.boolean(),
    status: DelegatedStatusSchema,
    issued_at: DatetimeSchema,
    expires_at: DatetimeSchema,
    revoked_at: DatetimeSchema.nullable(),
    last_used_at: DatetimeSchema.nullable(),
  })
  .strict();

// `fp_` and 43 unpadded base64url characters; `docs/contracts/delegated-credentials.md`.
const DelegatedSecretSchema = z.string().regex(/^fp_[A-Za-z0-9_-]{43}$/);

export const DelegatedCredentialCreatedSchema = z
  .object({
    credential: DelegatedCredentialSummarySchema,
    secret: DelegatedSecretSchema.nullable(),
    secret_available: z.boolean(),
  })
  .strict()
  .refine((value) => value.secret_available === (value.secret !== null), {
    message: 'secret_available must agree with the presence of a secret',
  });

export const DelegatedCredentialListSchema = z
  .object({ credentials: z.array(DelegatedCredentialSummarySchema) })
  .strict();

export const DelegatedCredentialCreateSchema = z
  .object({
    name: z.string().min(1).max(120),
    scopes: z.array(DelegatedScopeSchema).min(1).max(DELEGATED_SCOPES.length),
    role_ceiling: DelegatedRoleCeilingSchema,
    resource_mode: DelegatedResourceModeSchema,
    run_ids: z.array(UuidSchema).max(FIXED_RUN_MAX),
    expires_in_days: z.number().int().min(1).max(MAXIMUM_TTL_DAYS),
  })
  .strict()
  .superRefine((value, ctx) => {
    if (new Set(value.scopes).size !== value.scopes.length)
      ctx.addIssue({ code: 'custom', path: ['scopes'], message: 'Choose each scope once.' });
    const distinct = new Set(value.run_ids).size;
    if (value.resource_mode === 'runs') {
      if (distinct !== value.run_ids.length || distinct < FIXED_RUN_MIN || distinct > FIXED_RUN_MAX)
        ctx.addIssue({
          code: 'custom',
          path: ['run_ids'],
          message: `Choose ${FIXED_RUN_MIN} to ${FIXED_RUN_MAX} distinct runs.`,
        });
    } else if (value.run_ids.length > 0)
      ctx.addIssue({
        code: 'custom',
        path: ['run_ids'],
        message: 'Runs belong only to a fixed-run credential.',
      });
    if (value.scopes.includes('artifacts:draft') && value.role_ceiling === 'viewer')
      ctx.addIssue({
        code: 'custom',
        path: ['role_ceiling'],
        message: 'The draft scope needs at least a technician ceiling.',
      });
    if (value.scopes.includes('experiments:draft') && value.role_ceiling !== 'scientist')
      ctx.addIssue({
        code: 'custom',
        path: ['role_ceiling'],
        message: 'The experiment draft scope needs a scientist ceiling.',
      });
  });

export type DelegatedScope = z.infer<typeof DelegatedScopeSchema>;
export type DelegatedResourceMode = z.infer<typeof DelegatedResourceModeSchema>;
export type DelegatedRoleCeiling = z.infer<typeof DelegatedRoleCeilingSchema>;
export type DelegatedCredentialSummary = z.infer<typeof DelegatedCredentialSummarySchema>;
export type DelegatedCredentialCreated = z.infer<typeof DelegatedCredentialCreatedSchema>;
export type DelegatedCredentialList = z.infer<typeof DelegatedCredentialListSchema>;
export type DelegatedCredentialCreate = z.infer<typeof DelegatedCredentialCreateSchema>;
