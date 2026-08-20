import { z } from 'zod';

export const UserRoleSchema = z.enum(['admin', 'scientist', 'technician', 'viewer']);

export type UserRole = z.infer<typeof UserRoleSchema>;
