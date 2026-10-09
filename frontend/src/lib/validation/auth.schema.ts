import { z } from 'zod';

const WorkspaceAccessSchema = z.object({
  id: z.string().uuid(),
  slug: z.string().min(1),
  name: z.string().min(1),
  role: z.string().min(1),
});

export const PrincipalSchema = z.object({
  id: z.string().uuid(),
  display_name: z.string().min(1),
  principal_type: z.enum(['user', 'service']),
  roles: z.array(z.string().min(1)),
  email: z.string().email().nullable(),
  platform_roles: z.array(z.string().min(1)),
  workspaces: z.array(WorkspaceAccessSchema),
  active_workspace: WorkspaceAccessSchema.nullable(),
  example_workspace_id: z.string().uuid().nullable(),
  context_required: z.boolean(),
  catalogue_stale: z.boolean(),
  demo: z.boolean(),
});

export type WorkspaceAccess = z.infer<typeof WorkspaceAccessSchema>;
export type Principal = z.infer<typeof PrincipalSchema>;

/** Mirrors `MIN_PASSWORD_LENGTH` in `backend/app/core/passwords.py`; the server enforces it. */
export const MIN_PASSWORD_LENGTH = 12;
/** Mirrors `MAX_PASSWORD_LENGTH`: the server bounds the body before hashing. */
const MAX_PASSWORD_LENGTH = 1024;

export const LoginRequestSchema = z.object({
  email: z.string().trim().email(),
  // `min(1)`, not the policy floor: refusing short passwords client-side would tell an
  // attacker the floor before the server does.
  password: z.string().min(1).max(MAX_PASSWORD_LENGTH),
});

export const RequestAccessSchema = z.object({
  email: z.string().trim().email().max(255),
  display_name: z.string().trim().min(1).max(255),
  organization: z.string().trim().max(255).nullable(),
  reason: z.string().trim().max(2000).nullable(),
});

export const RequestAccessResponseSchema = z.object({
  status: z.literal('received'),
});

export const InvitePreviewSchema = z.object({
  email: z.string().email(),
  display_name: z.string().min(1),
});

export const AcceptInviteRequestSchema = z.object({
  token: z.string().min(1),
  password: z.string().min(MIN_PASSWORD_LENGTH).max(MAX_PASSWORD_LENGTH),
});

export const ForgotPasswordSchema = z.object({
  email: z.string().trim().email().max(255),
});

export const ForgotPasswordResponseSchema = z.object({
  status: z.literal('received'),
});

export const DemoAvailabilitySchema = z.object({
  available: z.boolean(),
});

export const PasswordResetPreviewSchema = z.object({
  email: z.string().email(),
  display_name: z.string().min(1),
});

export const PasswordResetRequestSchema = z.object({
  token: z.string().min(1),
  password: z.string().min(MIN_PASSWORD_LENGTH).max(MAX_PASSWORD_LENGTH),
});

export type DemoAvailability = z.infer<typeof DemoAvailabilitySchema>;
export type LoginRequest = z.infer<typeof LoginRequestSchema>;
export type ForgotPassword = z.infer<typeof ForgotPasswordSchema>;
export type PasswordResetPreview = z.infer<typeof PasswordResetPreviewSchema>;
export type PasswordResetRequest = z.infer<typeof PasswordResetRequestSchema>;
export type RequestAccess = z.infer<typeof RequestAccessSchema>;
export type InvitePreview = z.infer<typeof InvitePreviewSchema>;
export type AcceptInviteRequest = z.infer<typeof AcceptInviteRequestSchema>;
