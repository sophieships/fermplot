import { z } from 'zod';
import { UserRoleSchema } from './user.schema';

export const PrincipalSchema = z.object({
  id: z.string().uuid(),
  display_name: z.string().min(1),
  principal_type: z.enum(['user', 'service']),
  roles: z.array(UserRoleSchema),
});

export type Principal = z.infer<typeof PrincipalSchema>;
