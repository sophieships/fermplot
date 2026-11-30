import { z } from 'zod';

export const AccessRequestStatusFilterSchema = z.enum(['pending', 'approved', 'declined', 'all']);

export const ApproveAccessRequestBodySchema = z.object({
  platform_admin: z.boolean().optional(),
  grant_demo_workspace: z.boolean().optional(),
  workspace_name: z.string().trim().min(1).max(255).optional(),
});

export type AccessRequestStatusFilter = z.infer<typeof AccessRequestStatusFilterSchema>;
export type ApproveAccessRequestBody = z.infer<typeof ApproveAccessRequestBodySchema>;
