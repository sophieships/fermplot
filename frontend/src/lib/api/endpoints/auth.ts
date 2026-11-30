import { z } from 'zod';
import {
  type AcceptInviteRequest,
  AcceptInviteRequestSchema,
  type ForgotPassword,
  ForgotPasswordSchema,
  type LoginRequest,
  LoginRequestSchema,
  type PasswordResetRequest,
  PasswordResetRequestSchema,
  type RequestAccess,
  RequestAccessSchema,
} from '@/lib/validation/auth.schema';
import { UuidSchema } from '@/lib/validation/common.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import { parseRequest } from '../parse-request';
import type { RequestConfig } from '../types';

export type Principal = components['schemas']['Principal'];
export type WorkspaceAccess = components['schemas']['WorkspaceAccess'];

const ActiveWorkspaceIdSchema = z.looseObject({
  active_workspace: z.looseObject({ id: UuidSchema }).nullable(),
});

// `workspaceId: null`: a sign-in or refresh must not carry a stale `X-Workspace-ID`.
// If `NEXT_PUBLIC_API_URL` ever points at another origin these calls need
// `credentials: 'include'` and the backend's ALLOWED_ORIGINS must list this origin.
const noWorkspace = { workspaceId: null } as const;
const principalConfig = { ...noWorkspace, schema: ActiveWorkspaceIdSchema };

export const authAPI = {
  me: (workspaceId: string | null = null, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/auth/me',
      {},
      {
        ...config,
        workspaceId,
        schema: ActiveWorkspaceIdSchema,
      }
    ),

  login: (credentials: LoginRequest) =>
    openapiRequest(
      'post',
      '/api/auth/login',
      { body: parseRequest(LoginRequestSchema, credentials) },
      principalConfig
    ),

  demoAvailability: () => openapiRequest('get', '/api/auth/demo', {}, noWorkspace),

  startDemo: () => openapiRequest('post', '/api/auth/demo', {}, principalConfig),

  logout: (): Promise<null> => openapiRequest('post', '/api/auth/logout', {}, noWorkspace),

  requestAccess: (data: RequestAccess) =>
    openapiRequest(
      'post',
      '/api/auth/request-access',
      { body: parseRequest(RequestAccessSchema, data) },
      noWorkspace
    ),

  invitePreview: (token: string) =>
    openapiRequest('get', '/api/auth/invite', { params: { query: { token } } }, noWorkspace),

  acceptInvite: (data: AcceptInviteRequest) =>
    openapiRequest(
      'post',
      '/api/auth/accept-invite',
      { body: parseRequest(AcceptInviteRequestSchema, data) },
      principalConfig
    ),

  forgotPassword: (data: ForgotPassword) =>
    openapiRequest(
      'post',
      '/api/auth/forgot-password',
      { body: parseRequest(ForgotPasswordSchema, data) },
      noWorkspace
    ),

  passwordResetPreview: (token: string) =>
    openapiRequest(
      'get',
      '/api/auth/password-reset',
      { params: { query: { token } } },
      noWorkspace
    ),

  resetPassword: (data: PasswordResetRequest) =>
    openapiRequest(
      'post',
      '/api/auth/password-reset',
      { body: parseRequest(PasswordResetRequestSchema, data) },
      principalConfig
    ),
};
