import { z } from 'zod';
import {
  type RecomputeRequest,
  RecomputeRequestSchema,
  type responseBatchSchema,
} from '@/lib/validation/experiment-responses.schema';
import { RevisionSchema } from '@/lib/validation/experiments.schema';
import {
  type RefreshRequest,
  RefreshRequestSchema,
} from '@/lib/validation/response-history.schema';
import { experimentEtag } from '../entity-tag';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type ResponseBatch = z.infer<
  ReturnType<typeof responseBatchSchema<Schemas['ScientificSpecV2-Input']>>
>;
export type ResponseDefinition = Schemas['ResponseDefinitionRead'];
export type ScalarResponseDefinition = ResponseDefinition & {
  active_spec: Schemas['SpecVersionV1Read'];
};
export type ResponsePage = Schemas['ResponseListResponse'];
export type ResponseJob = Schemas['ResponseJobRead'];
export type ResponseJobState = ResponseJob['state'];
export type ResponseJobPage = Schemas['ResponseJobListResponse'];
export type JobCommandReceipt = Schemas['JobCommandReceiptRead'];
export type ResponseHistoryEntry = Schemas['ResponseHistoryEntry'];
export type ResponseFieldChange = Schemas['ResponseFieldChange'];
export type ResponseDiff = Schemas['ResponseHistoryDiff'];

type ResponsePageParams = { offset?: number; limit?: number; include_retired?: boolean };
type JobPageParams = {
  offset: number;
  limit: number;
  batch_id?: string;
  state?: ResponseJobState;
};

const JobControlTagSchema = z.string().regex(/^"response_job:[0-9a-fA-F-]{36}:(0|[1-9][0-9]*)"$/);
const JobControlSchema = z.looseObject({ etag: JobControlTagSchema });
const JobPageControlSchema = z.transform((page: ResponseJobPage, context) => {
  page.jobs?.forEach((job, index) => {
    const parsed = JobControlTagSchema.safeParse(job.etag);
    if (!parsed.success)
      for (const issue of parsed.error.issues)
        context.addIssue({ ...issue, path: ['jobs', index, 'etag'] });
  });
  return page;
});

export const experimentResponsesAPI = {
  list: async (id: string, params: ResponsePageParams = {}, config: RequestConfig = {}) => {
    const response = await openapiConditional(
      '/api/experiments/{experiment_id}/responses',
      { params: { path: { experiment_id: id }, query: params } },
      { ...config, params: undefined }
    );
    const revision = RevisionSchema.safeParse(response.etag?.split(':')[2]?.slice(0, -1));
    if (
      response.notModified ||
      !revision.success ||
      response.etag !== experimentEtag({ id, record_revision: revision.data })
    ) {
      throw new ValidationError(
        'The design response did not include a current experiment revision.',
        null
      );
    }
    return { data: response.data, etag: response.etag };
  },
  save: (id: string, body: ResponseBatch, key: string, etag: string, config: RequestConfig = {}) =>
    openapiRequest(
      'put',
      '/api/experiments/{experiment_id}/responses',
      {
        body,
        params: {
          path: { experiment_id: id },
          header: { 'Idempotency-Key': key, 'If-Match': etag },
        },
      },
      { ...config, headers: undefined }
    ),
  recompute: (
    id: string,
    body: RecomputeRequest,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/responses/recompute',
      {
        body: RecomputeRequestSchema.parse(body),
        params: {
          path: { experiment_id: id },
          header: { 'Idempotency-Key': key, 'If-Match': etag },
        },
      },
      { ...config, headers: undefined }
    ),
  refresh: (
    id: string,
    body: RefreshRequest,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/responses/refresh',
      {
        body: RefreshRequestSchema.parse(body),
        params: {
          path: { experiment_id: id },
          header: { 'Idempotency-Key': key, 'If-Match': etag },
        },
      },
      { ...config, headers: undefined }
    ),
  history: (
    id: string,
    responseId: string,
    runId: string,
    offset: number,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/responses/{response_id}/history',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: id, response_id: responseId },
          query: { run_id: runId, limit: 20, offset },
        },
      },
      { ...config, params: undefined }
    ),
  diff: (
    id: string,
    responseId: string,
    runId: string,
    from: string,
    to: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/responses/{response_id}/diff',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: id, response_id: responseId },
          query: { run_id: runId, from_execution_id: from, to_execution_id: to },
        },
      },
      { ...config, params: undefined }
    ),
  jobs: (id: string, params: JobPageParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/response-jobs',
      { cache: 'no-store', params: { path: { experiment_id: id }, query: params } },
      { ...config, params: undefined, schema: JobPageControlSchema }
    ),
  job: (jobId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/response-jobs/{job_id}',
      { cache: 'no-store', params: { path: { job_id: jobId } } },
      { ...config, schema: JobControlSchema }
    ),
  cancelJob: (jobId: string, key: string, etag: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/response-jobs/{job_id}/cancel',
      {
        params: { path: { job_id: jobId }, header: { 'Idempotency-Key': key, 'If-Match': etag } },
      },
      // The operation has no declared body, but existing requests send an empty JSON object.
      { ...config, headers: { 'Content-Type': 'application/json' }, body: '{}' }
    ),
};
