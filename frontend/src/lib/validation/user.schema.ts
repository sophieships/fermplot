import { z } from 'zod';
import { DatetimeSchema, UuidSchema } from './common.schema';

export const UserRoleSchema = z.enum(['admin', 'scientist', 'technician', 'viewer']);

export const UserStatusSchema = z.enum(['active', 'inactive', 'pending']);

export const UserSchema = z.object({
  id: UuidSchema,
  email: z.string().email(),
  name: z.string().min(1).max(100),
  role: UserRoleSchema,
  status: UserStatusSchema,
  department: z.string().optional(),
  lastLogin: DatetimeSchema.optional(),
  createdAt: DatetimeSchema,
  updatedAt: DatetimeSchema,
});

export const TeamMemberSchema = UserSchema.extend({
  joinedAt: DatetimeSchema,
  permissions: z.array(z.string()),
});

export const TeamSchema = z.object({
  id: UuidSchema,
  name: z.string().min(1).max(100),
  description: z.string().max(500).optional(),
  leaderId: UuidSchema,
  members: z.array(TeamMemberSchema),
  createdAt: DatetimeSchema,
  updatedAt: DatetimeSchema,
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
