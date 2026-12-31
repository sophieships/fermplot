import type { RequiredChangeReason } from '@/lib/change-reason';
import { ChangeReasonPayloadSchema, UuidSchema } from '@/lib/validation/common.schema';
import type { components, paths } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import { parseRequest } from '../parse-request';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
type ListQuery = NonNullable<paths['/api/ingestions']['get']['parameters']['query']>;
type RunQuery = NonNullable<paths['/api/runs/{run_id}/ingestions']['get']['parameters']['query']>;

export type IngestionJobDetail = Schemas['IngestionJobDetail'];
export type IngestionJobListItem = Schemas['IngestionJobListItem'];
export type IngestionJobListResponse = Schemas['IngestionJobListResponse'];
export type RunIngestionHistoryResponse = Schemas['RunIngestionHistoryResponse'];
export type IngestionAcceptedResponse = Schemas['IngestionAcceptedResponse'];

type IngestionsListParams = Omit<ListQuery, 'status'> & {
  status?: readonly Schemas['IngestionJobStatus'][];
};

type RunIngestionParams = Omit<RunQuery, 'status'> & Pick<IngestionsListParams, 'status'>;

export function resolutionWithDefaults(
  status: Schemas['ResolutionStatus']
): Schemas['ResolutionStatus'] {
  const { unresolved = [] } = status;
  return { ...status, unresolved };
}

export const ingestionsAPI = {
  list: (params?: IngestionsListParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/ingestions',
      { params: { query: params && { ...params, status: params.status?.slice() } } },
      { ...config, params: undefined }
    ),

  listForRun: (runId: string, params: RunIngestionParams = {}, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/ingestions',
      {
        params: { path: { run_id: runId }, query: { ...params, status: params.status?.slice() } },
      },
      { ...config, params: undefined }
    ),

  get: async (jobId: string, config: RequestConfig = {}) => {
    const job = await openapiRequest(
      'get',
      '/api/ingestions/{job_id}',
      { params: { path: { job_id: jobId } } },
      config
    );
    if (!job) return job;
    const { step_details = {}, retry_allowed = false, result } = job;
    if (!result) return { ...job, step_details, retry_allowed };

    const { skipped_measurements = [], warnings = [], resolution_status } = result;
    return {
      ...job,
      step_details,
      retry_allowed,
      result: {
        ...result,
        skipped_measurements,
        warnings,
        resolution_status: resolutionWithDefaults(resolution_status),
      },
    };
  },

  retry: (jobId: string, key: string) =>
    openapiRequest('post', '/api/ingestions/{job_id}/retry', {
      params: { path: { job_id: jobId }, header: { 'Idempotency-Key': key } },
    }),

  reprocess: (
    dataSourceId: string,
    body: RequiredChangeReason & { apply_mapping_to_layout?: string },
    key: string
  ) =>
    openapiRequest('post', '/api/ingestions/{data_source_id}/reprocess', {
      body: parseRequest(
        ChangeReasonPayloadSchema.safeExtend({ apply_mapping_to_layout: UuidSchema.optional() }),
        body
      ),
      params: { path: { data_source_id: dataSourceId }, header: { 'Idempotency-Key': key } },
    }),
};
