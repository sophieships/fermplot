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
import type { RequestConfig } from '../types';

function parseRequest<T>(schema: { parse: (value: unknown) => T }, data: unknown): T {
  try {
    return schema.parse(data);
  } catch (error) {
    throw new ValidationError('Request validation failed', error);
  }
}

// `workspaceId: null`: a sign-in or refresh must not carry a stale `X-Workspace-ID`.
// `retry: { times: 1 }`: the default retries 429/5xx three times, which burns the login limit.
// If `NEXT_PUBLIC_API_URL` ever points at another origin these calls need
// `credentials: 'include'` and the backend's ALLOWED_ORIGINS must list this origin.
const noWorkspace = { workspaceId: null, retry: { times: 1 } } as const;

export const authAPI = {
  me: (workspaceId: string | null = null, config: RequestConfig = {}) =>
    apiClient.get<Principal>('/auth/me', {
      retry: { times: 1 },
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

  refresh: () =>
    apiClient.post<Principal>('/auth/refresh', undefined, {
      ...noWorkspace,
      schema: PrincipalSchema,
    }),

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
