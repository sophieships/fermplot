import { z } from 'zod';

export const PrincipalSchema = z.object({
  id: z.string(),
  display_name: z.string(),
  principal_type: z.string(), // "user" | "service"
  roles: z.array(z.string()),
});

export type Principal = z.infer<typeof PrincipalSchema>;
