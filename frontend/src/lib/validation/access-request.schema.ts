import { z } from 'zod';
import { CountSchema, UuidSchema } from './common.schema';

const AccessRequestStatusSchema = z.enum(['pending', 'approved', 'declined']);
export const AccessRequestStatusFilterSchema = z.enum([
  ...AccessRequestStatusSchema.options,
  'all',
]);

const AccessRequestSchema = z.object({
  id: UuidSchema,
  email: z.string().email(),
  display_name: z.string().min(1),
  organization: z.string().nullable(),
  reason: z.string().nullable(),
  status: AccessRequestStatusSchema,
  created_at: z.string().min(1),
  decided_at: z.string().nullable(),
  decided_by_user_id: UuidSchema.nullable(),
  user_id: UuidSchema.nullable(),
});

export const AccessRequestListResponseSchema = z.object({
  requests: z.array(AccessRequestSchema),
  total: CountSchema,
});

const UserMembershipSchema = z.object({
  workspace_id: UuidSchema,
  workspace_slug: z.string().min(1),
  workspace_name: z.string().min(1),
  role: z.string().min(1),
  is_active: z.boolean(),
});

const UserReadSchema = z.object({
  id: UuidSchema,
  email: z.string().email(),
  display_name: z.string().min(1),
  is_active: z.boolean(),
  platform_roles: z.array(z.string()),
  memberships: z.array(UserMembershipSchema),
});

export const ApproveAccessRequestBodySchema = z.object({
  platform_admin: z.boolean().optional(),
  grant_demo_workspace: z.boolean().optional(),
  workspace_name: z.string().trim().min(1).max(255).optional(),
});

export const InviteLinkSchema = z.object({
  invite_url: z.string().url(),
  invite_expires_at: z.string().min(1),
});

export const ApproveAccessRequestResponseSchema = InviteLinkSchema.extend({
  request: AccessRequestSchema,
  user: UserReadSchema,
});

export const DeclineAccessRequestResponseSchema = z.object({
  request: AccessRequestSchema,
});

export type AccessRequestStatus = z.infer<typeof AccessRequestStatusSchema>;
export type AccessRequestStatusFilter = z.infer<typeof AccessRequestStatusFilterSchema>;
export type AccessRequest = z.infer<typeof AccessRequestSchema>;
export type AccessRequestListResponse = z.infer<typeof AccessRequestListResponseSchema>;
export type ApproveAccessRequestBody = z.infer<typeof ApproveAccessRequestBodySchema>;
export type ApproveAccessRequestResponse = z.infer<typeof ApproveAccessRequestResponseSchema>;
export type DeclineAccessRequestResponse = z.infer<typeof DeclineAccessRequestResponseSchema>;
export type InviteLink = z.infer<typeof InviteLinkSchema>;
