import { z } from 'zod';
import {
  type DataRevision,
  DataRevisionSchema,
  DatetimeSchema,
} from '@/lib/validation/common.schema';
import {
  type AssayResultCreateRequest,
  AssayResultCreateRequestSchema,
  type ParsedAssayResultCreateRequest,
  type ParsedSampleCreateRequest,
  type SampleCreateRequest,
  SampleCreateRequestSchema,
} from '@/lib/validation/samples.schema';
import { runDataCommandHeaders } from '../entity-tag';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';

export type {
  AssayResultCreateRequest,
  SampleCreateRequest,
} from '@/lib/validation/samples.schema';

type Schemas = components['schemas'];
export type SampleRead = Schemas['SampleRead'];
export type WithdrawalKind = SampleRead['withdrawal_kind'];
export type SampleReceipt = Schemas['RunCommandReceiptRead'];
export type AssayResultRead = Schemas['AssayResultRead'];
export type SampleCorrectRequest = Schemas['SampleCorrectRequest'];
export type AssayResultCorrectRequest = Schemas['AssayResultCorrectRequest'];
export type CorrectionRead = Schemas['CorrectionRead'];
export type Censoring = NonNullable<AssayResultRead['censoring']>;

const timestampFields = { created_at: DatetimeSchema, updated_at: DatetimeSchema };
const SampleTimestampsSchema = z.looseObject({
  samples: z.array(
    z.looseObject({
      ...timestampFields,
      sample_ts_utc: DatetimeSchema.nullish(),
    })
  ),
});
const AssayTimestampsSchema = z.looseObject({
  assay_results: z.array(z.looseObject(timestampFields)),
});

function receiptCompletionSchema(kind: 'sample' | 'assay_result') {
  return z.looseObject({
    result: z.looseObject({ kind: z.literal(kind), data_revision: DataRevisionSchema }),
  });
}

const SampleCompletionSchema = receiptCompletionSchema('sample');
const AssayCompletionSchema = receiptCompletionSchema('assay_result');

interface SamplesListParams {
  limit?: number;
  offset?: number;
  cursor?: boolean;
  after_id?: string;
}

interface AssayResultsListParams {
  result_id?: string;
  sample_id?: string;
  metric_code?: string;
  quality?: string;
  limit?: number;
  offset?: number;
  cursor?: boolean;
  after_id?: string;
}

interface BoundedListResult<T> {
  items: T[];
  total: number;
  truncated: boolean;
}

const LIST_ALL_PAGE_SIZE = 500;
const LIST_ALL_MAX_PAGES = 10;

async function listAllPages<T extends { id: string }>(
  fetchPage: (
    limit: number,
    afterId?: string
  ) => Promise<{
    items: T[];
    total: number;
    hasMore: boolean;
    nextCursor?: string | null;
  }>
): Promise<BoundedListResult<T>> {
  const items: T[] = [];
  const seenIds = new Set<string>();
  let afterId: string | undefined;
  let total = 0;

  for (let page = 0; page < LIST_ALL_MAX_PAGES; page += 1) {
    const response = await fetchPage(LIST_ALL_PAGE_SIZE, afterId);
    const rawItemCount = response.items.length;
    total = response.total;

    for (const item of response.items) {
      if (!seenIds.has(item.id)) {
        seenIds.add(item.id);
        items.push(item);
      }
    }

    if (!response.hasMore) {
      return { items, total, truncated: items.length !== total };
    }
    if (rawItemCount === 0) {
      throw new Error('Paginated assay request stalled on an empty page');
    }
    if (!response.nextCursor || response.nextCursor === afterId) {
      throw new Error('Paginated assay request did not provide a new cursor');
    }

    afterId = response.nextCursor;
  }

  return { items, total, truncated: true };
}

export const samplesAPI = {
  corrections: (sampleId: string) =>
    openapiRequest('get', '/api/samples/{sample_id}/corrections', {
      params: { path: { sample_id: sampleId } },
    }),

  correct: (
    sampleId: string,
    body: SampleCorrectRequest,
    key: string,
    precondition?: { runId: string; revision: DataRevision }
  ) =>
    openapiRequest(
      'post',
      '/api/samples/{sample_id}/corrections',
      {
        body,
        params: {
          path: { sample_id: sampleId },
          header: precondition
            ? runDataCommandHeaders(precondition.runId, precondition.revision, key)
            : { 'Idempotency-Key': key },
        },
      },
      { schema: SampleCompletionSchema }
    ),

  listRun: (runId: string, params?: SamplesListParams) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/samples',
      {
        params: { path: { run_id: runId }, query: params },
      },
      { schema: SampleTimestampsSchema }
    ),

  listAllRun: (runId: string, params?: SamplesListParams) =>
    listAllPages<SampleRead>(async (limit, afterId) => {
      const response = await samplesAPI.listRun(runId, {
        ...params,
        limit,
        offset: 0,
        cursor: true,
        after_id: afterId,
      });
      return {
        items: response.samples,
        total: response.total,
        hasMore: response.has_more,
        nextCursor: response.next_cursor,
      };
    }),

  create: async (
    runId: string,
    request: SampleCreateRequest,
    key: string,
    revision?: DataRevision
  ) => {
    let body: ParsedSampleCreateRequest;
    try {
      body = SampleCreateRequestSchema.parse(request);
    } catch (error) {
      throw new ValidationError('Request validation failed', error);
    }
    return openapiRequest(
      'post',
      '/api/runs/{run_id}/samples',
      {
        body,
        params: {
          path: { run_id: runId },
          header:
            revision === undefined
              ? { 'Idempotency-Key': key }
              : runDataCommandHeaders(runId, revision, key),
        },
      },
      { schema: SampleCompletionSchema }
    );
  },
};

export const assayResultsAPI = {
  corrections: (resultId: string) =>
    openapiRequest('get', '/api/assay-results/{result_id}/corrections', {
      params: { path: { result_id: resultId } },
    }),

  correct: (resultId: string, body: AssayResultCorrectRequest, key: string) =>
    openapiRequest(
      'post',
      '/api/assay-results/{result_id}/corrections',
      {
        body,
        params: { path: { result_id: resultId }, header: { 'Idempotency-Key': key } },
      },
      { schema: AssayCompletionSchema }
    ),

  listRun: (runId: string, params?: AssayResultsListParams) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/assay-results',
      {
        params: { path: { run_id: runId }, query: params },
      },
      { schema: AssayTimestampsSchema }
    ),

  listAllRun: (runId: string, params?: AssayResultsListParams) =>
    listAllPages<AssayResultRead>(async (limit, afterId) => {
      const response = await assayResultsAPI.listRun(runId, {
        ...params,
        limit,
        offset: 0,
        cursor: true,
        after_id: afterId,
      });
      return {
        items: response.assay_results,
        total: response.total,
        hasMore: response.has_more,
        nextCursor: response.next_cursor,
      };
    }),

  create: async (sampleId: string, request: AssayResultCreateRequest, key: string) => {
    let body: ParsedAssayResultCreateRequest;
    try {
      body = AssayResultCreateRequestSchema.parse(request);
    } catch (error) {
      throw new ValidationError('Request validation failed', error);
    }
    return openapiRequest(
      'post',
      '/api/samples/{sample_id}/assay-results',
      {
        body,
        params: { path: { sample_id: sampleId }, header: { 'Idempotency-Key': key } },
      },
      { schema: AssayCompletionSchema }
    );
  },
};
