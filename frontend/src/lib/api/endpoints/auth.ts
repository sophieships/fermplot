import {
  type AcceptInviteRequest,
  AcceptInviteRequestSchema,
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

// Every call here passes `workspaceId: null` so no stale `X-Workspace-ID` rides
// along: a sign-in or a refresh must resolve the principal's own context, not
// one remembered from a previous session.
//
// Cookie note: `apiClient` sets no `credentials` option, so fetch defaults to
// `same-origin`. That is correct while `baseURL` is `/api` and the browser
// reaches the backend through Next's rewrite or nginx on the same origin — the
// session cookies are first-party and travel automatically. If
// `NEXT_PUBLIC_API_URL` is ever pointed at a different origin, these calls need
// `credentials: 'include'` AND the backend's ALLOWED_ORIGINS must list this
// origin, or the cookies silently stop being sent.
//
// `retry: { times: 1 }` everywhere: the client's default retries 429 and 5xx
// three times with backoff, which on these routes burns the login limit and
// delays the "too many attempts" message by seconds. One attempt, one answer.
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

  // 204 with no body: the client resolves to null.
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

  // Always a 202: the server answers the same whether or not the address is
  // known, so nothing here can tell the caller which.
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
