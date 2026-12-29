import type { ChangeReason } from '@/lib/change-reason';
import { apiClient, type BlobDownload } from '../client';
import type { components, operations } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type { ChangeReason };
export type AuditAction = components['schemas']['AuditAction'];
export type AuditTargetType = components['schemas']['TargetType'];
export type AuditLogEntry = components['schemas']['AuditLogEntry'];
export type AuditLogListResponse = components['schemas']['AuditLogListResponse'];

type WorkspaceAuditLogQuery = NonNullable<
  operations['get_workspace_audit_logs_api_workspace_audit_logs_get']['parameters']['query']
>;

export type WorkspaceAuditLogParams = Omit<WorkspaceAuditLogQuery, 'format'>;

type CleanAuditQuery = {
  actor?: string;
  action?: AuditAction;
  target_type?: AuditTargetType;
  target_id?: string;
  change_reason?: ChangeReason;
  from_date?: string;
  to_date?: string;
  limit?: number;
  offset?: number;
};

function cleanParams(params: WorkspaceAuditLogParams): CleanAuditQuery {
  const query: CleanAuditQuery = {};
  const actor = params.actor?.trim();
  if (actor) query.actor = actor;
  if (params.action) query.action = params.action;
  if (params.target_type) query.target_type = params.target_type;
  const targetId = params.target_id?.trim();
  if (targetId) query.target_id = targetId;
  if (params.change_reason) query.change_reason = params.change_reason;
  const fromDate = params.from_date?.trim();
  if (fromDate) query.from_date = fromDate;
  const toDate = params.to_date?.trim();
  if (toDate) query.to_date = toDate;
  if (params.limit != null) query.limit = params.limit;
  if (params.offset != null) query.offset = params.offset;
  return query;
}

export const workspaceAuditLogsAPI = {
  list: async (
    params: WorkspaceAuditLogParams = {},
    config: RequestConfig = {}
  ): Promise<AuditLogListResponse> => {
    const response = await openapiRequest(
      'get',
      '/api/workspace-audit-logs',
      { params: { query: cleanParams(params) } },
      { ...config, cache: 'no-store', params: undefined, schema: undefined }
    );
    if (typeof response === 'string') {
      throw new TypeError('Unexpected text response for JSON workspace audit log list');
    }
    return response;
  },

  exportCsv: (
    params: WorkspaceAuditLogParams = {},
    config: Omit<RequestConfig, 'schema'> = {}
  ): Promise<BlobDownload> =>
    apiClient.getBlob('/workspace-audit-logs', {
      ...config,
      cache: 'no-store',
      params: { ...cleanParams(params), format: 'csv' },
    }),
};
