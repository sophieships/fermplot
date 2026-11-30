import {
  type AccessRequestStatusFilter,
  type ApproveAccessRequestBody,
  ApproveAccessRequestBodySchema,
} from '@/lib/validation/access-request.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import { parseRequest } from '../parse-request';

export type AccessRequest = components['schemas']['AccessRequestRead'];
export type AccessRequestStatus = AccessRequest['status'];
export type ApproveAccessRequestResponse = components['schemas']['AccessRequestApproved'];

// The directory is global, so no workspace header: a stale `X-Workspace-ID` is meaningless here.
const noWorkspace = { workspaceId: null } as const;

export const accessRequestsAPI = {
  list: (status: AccessRequestStatusFilter = 'pending') =>
    openapiRequest('get', '/api/access-requests', { params: { query: { status } } }, noWorkspace),

  approve: (requestId: string, body: ApproveAccessRequestBody, key: string) =>
    openapiRequest(
      'post',
      '/api/access-requests/{request_id}/approve',
      {
        params: { path: { request_id: requestId }, header: { 'Idempotency-Key': key } },
        body: parseRequest(ApproveAccessRequestBodySchema, body),
      },
      noWorkspace
    ),

  decline: (requestId: string) =>
    openapiRequest(
      'post',
      '/api/access-requests/{request_id}/decline',
      { params: { path: { request_id: requestId } } },
      noWorkspace
    ),
};
