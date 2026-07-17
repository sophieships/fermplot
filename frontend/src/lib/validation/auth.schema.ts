import { z } from 'zod';

export const WorkspaceAccessSchema = z.object({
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
  context_required: z.boolean(),
});

export type WorkspaceAccess = z.infer<typeof WorkspaceAccessSchema>;
export type Principal = z.infer<typeof PrincipalSchema>;
