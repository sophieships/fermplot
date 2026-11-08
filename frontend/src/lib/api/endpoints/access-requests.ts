import {
  type AccessRequestListResponse,
  AccessRequestListResponseSchema,
  type AccessRequestStatusFilter,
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

// The directory is global, so no workspace header: a stale `X-Workspace-ID` is meaningless here.
const noWorkspace = { workspaceId: null } as const;

export const accessRequestsAPI = {
  list: (status: AccessRequestStatusFilter = 'pending') =>
    apiClient.get<AccessRequestListResponse>('/access-requests', {
      ...noWorkspace,
      params: { status },
      schema: AccessRequestListResponseSchema,
    }),

  approve: (requestId: string, body: ApproveAccessRequestBody, key: string) =>
    apiClient.post<ApproveAccessRequestResponse>(
      `/access-requests/${encodeURIComponent(requestId)}/approve`,
      parseRequest(ApproveAccessRequestBodySchema, body),
      {
        ...noWorkspace,
        headers: { 'Idempotency-Key': key },
        schema: ApproveAccessRequestResponseSchema,
      }
    ),

  decline: (requestId: string) =>
    apiClient.post<DeclineAccessRequestResponse>(
      `/access-requests/${encodeURIComponent(requestId)}/decline`,
      undefined,
      { ...noWorkspace, schema: DeclineAccessRequestResponseSchema }
    ),
};
