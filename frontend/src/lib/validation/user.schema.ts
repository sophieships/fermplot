import { z } from 'zod';

export const UserRoleSchema = z.enum([
  'admin',
  'scientist',
  'technician',
  'viewer',
]);

export const UserStatusSchema = z.enum([
  'active',
  'inactive',
  'pending',
]);

export const UserSchema = z.object({
  id: z.string().uuid(),
  email: z.string().email(),
  name: z.string().min(1).max(100),
  role: UserRoleSchema,
  status: UserStatusSchema,
  department: z.string().optional(),
  lastLogin: z.string().datetime().optional(),
  createdAt: z.string().datetime(),
  updatedAt: z.string().datetime(),
});

export const TeamMemberSchema = UserSchema.extend({
  joinedAt: z.string().datetime(),
  permissions: z.array(z.string()),
});

export const TeamSchema = z.object({
  id: z.string().uuid(),
  name: z.string().min(1).max(100),
  description: z.string().max(500).optional(),
  leaderId: z.string().uuid(),
  members: z.array(TeamMemberSchema),
  createdAt: z.string().datetime(),
  updatedAt: z.string().datetime(),
});

export const UserPreferencesSchema = z.object({
  theme: z.enum(['light', 'dark', 'system']),
  emailNotifications: z.boolean(),
  defaultView: z.string(),
  chartPreferences: z.object({
    defaultType: z.enum(['line', 'scatter', 'bar']),
    showGrid: z.boolean(),
    showLegend: z.boolean(),
  }),
});

export type User = z.infer<typeof UserSchema>;
export type UserRole = z.infer<typeof UserRoleSchema>;
export type UserStatus = z.infer<typeof UserStatusSchema>;
export type Team = z.infer<typeof TeamSchema>;
export type TeamMember = z.infer<typeof TeamMemberSchema>;
export type UserPreferences = z.infer<typeof UserPreferencesSchema>;