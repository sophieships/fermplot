import {
  type AcceptInviteRequest,
  AcceptInviteRequestSchema,
  type DemoAvailability,
  DemoAvailabilitySchema,
  type ForgotPassword,
  ForgotPasswordResponseSchema,
  ForgotPasswordSchema,
  type InvitePreview,
  InvitePreviewSchema,
  type LoginRequest,
  LoginRequestSchema,
  type PasswordResetPreview,
  PasswordResetPreviewSchema,
  type PasswordResetRequest,
  PasswordResetRequestSchema,
  type Principal,
  PrincipalSchema,
  type RequestAccess,
  RequestAccessResponseSchema,
  RequestAccessSchema,
} from '@/lib/validation/auth.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import type { RequestConfig } from '../types';

function parseRequest<T>(schema: { parse: (value: unknown) => T }, data: unknown): T {
  try {
    return schema.parse(data);
  } catch (error) {
    throw new ValidationError('Request validation failed', error);
  }
}

// `workspaceId: null`: a sign-in or refresh must not carry a stale `X-Workspace-ID`.
const noWorkspace = { workspaceId: null } as const;

export const authAPI = {
  mode: () => apiClient.get<components['schemas']['AuthModeResponse']>('/auth/mode', noWorkspace),

  me: (workspaceId: string | null = null, config: RequestConfig = {}) =>
    apiClient.get<Principal>('/auth/me', {
      ...config,
      workspaceId,
      schema: PrincipalSchema,
    }),

  login: (credentials: LoginRequest) =>
    apiClient.post<Principal>('/auth/login', parseRequest(LoginRequestSchema, credentials), {
      ...noWorkspace,
      schema: PrincipalSchema,
    }),

  demoAvailability: () =>
    apiClient.get<DemoAvailability>('/auth/demo', {
      ...noWorkspace,
      schema: DemoAvailabilitySchema,
    }),

  startDemo: () =>
    apiClient.post<Principal>('/auth/demo', undefined, {
      ...noWorkspace,
      schema: PrincipalSchema,
    }),

  logout: () => apiClient.post<null>('/auth/logout', undefined, noWorkspace),

  requestAccess: (data: RequestAccess) =>
    apiClient.post('/auth/request-access', parseRequest(RequestAccessSchema, data), {
      ...noWorkspace,
      schema: RequestAccessResponseSchema,
    }),

  invitePreview: (token: string) =>
    apiClient.get<InvitePreview>('/auth/invite', {
      ...noWorkspace,
      params: { token },
      schema: InvitePreviewSchema,
    }),

  acceptInvite: (data: AcceptInviteRequest) =>
    apiClient.post<Principal>(
      '/auth/accept-invite',
      parseRequest(AcceptInviteRequestSchema, data),
      {
        ...noWorkspace,
        schema: PrincipalSchema,
      }
    ),

  forgotPassword: (data: ForgotPassword) =>
    apiClient.post('/auth/forgot-password', parseRequest(ForgotPasswordSchema, data), {
      ...noWorkspace,
      schema: ForgotPasswordResponseSchema,
    }),

  passwordResetPreview: (token: string) =>
    apiClient.get<PasswordResetPreview>('/auth/password-reset', {
      ...noWorkspace,
      params: { token },
      schema: PasswordResetPreviewSchema,
    }),

  resetPassword: (data: PasswordResetRequest) =>
    apiClient.post<Principal>(
      '/auth/password-reset',
      parseRequest(PasswordResetRequestSchema, data),
      {
        ...noWorkspace,
        schema: PrincipalSchema,
      }
    ),
};
