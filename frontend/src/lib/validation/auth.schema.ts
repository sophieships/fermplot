import { z } from 'zod';

export const MIN_PASSWORD_LENGTH = 12;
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

export const AcceptInviteRequestSchema = z.object({
  token: z.string().min(1),
  password: z.string().min(MIN_PASSWORD_LENGTH).max(MAX_PASSWORD_LENGTH),
});

export const ForgotPasswordSchema = z.object({
  email: z.string().trim().email().max(255),
});

export const PasswordResetRequestSchema = z.object({
  token: z.string().min(1),
  password: z.string().min(MIN_PASSWORD_LENGTH).max(MAX_PASSWORD_LENGTH),
});

export type LoginRequest = z.infer<typeof LoginRequestSchema>;
export type ForgotPassword = z.infer<typeof ForgotPasswordSchema>;
export type PasswordResetRequest = z.infer<typeof PasswordResetRequestSchema>;
export type RequestAccess = z.infer<typeof RequestAccessSchema>;
export type AcceptInviteRequest = z.infer<typeof AcceptInviteRequestSchema>;
