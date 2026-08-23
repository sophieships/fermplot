import {
  type AccessRequestListResponse,
  AccessRequestListResponseSchema,
  type AccessRequestStatus,
  type ApproveAccessRequestBody,
  ApproveAccessRequestBodySchema,
  type ApproveAccessRequestResponse,
  ApproveAccessRequestResponseSchema,
  type DeclineAccessRequestResponse,
  DeclineAccessRequestResponseSchema,
} from '@/lib/validation/access-request.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';

function parseRequest<T>(schema: { parse: (value: unknown) => T }, data: unknown): T {
  try {
    return schema.parse(data);
  } catch (error) {
    throw new ValidationError('Request validation failed', error);
  }
}

// Platform-admin surface: the directory is global, so no workspace header is
// sent — a stale `X-Workspace-ID` would be meaningless here at best.
const noWorkspace = { workspaceId: null } as const;

export const accessRequestsAPI = {
  list: (status: AccessRequestStatus | 'all' = 'pending') =>
    apiClient.get<AccessRequestListResponse>('/access-requests', {
      ...noWorkspace,
      params: { status },
      schema: AccessRequestListResponseSchema,
    }),

  approve: (requestId: string, body: ApproveAccessRequestBody = {}) =>
    apiClient.post<ApproveAccessRequestResponse>(
      `/access-requests/${encodeURIComponent(requestId)}/approve`,
      parseRequest(ApproveAccessRequestBodySchema, body),
      { ...noWorkspace, schema: ApproveAccessRequestResponseSchema }
    ),

  decline: (requestId: string) =>
    apiClient.post<DeclineAccessRequestResponse>(
      `/access-requests/${encodeURIComponent(requestId)}/decline`,
      undefined,
      { ...noWorkspace, schema: DeclineAccessRequestResponseSchema }
    ),
};
