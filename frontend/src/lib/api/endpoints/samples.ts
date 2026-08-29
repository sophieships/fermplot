import {
  type AssayResultCreateRequest,
  AssayResultCreateRequestSchema,
  type AssayResultListResponse,
  AssayResultListResponseSchema,
  type AssayResultMutationResponse,
  AssayResultMutationResponseSchema,
  type AssayResultRead,
  type ParsedAssayResultCreateRequest,
  type ParsedSampleCreateRequest,
  type SampleCreateRequest,
  SampleCreateRequestSchema,
  type SampleListResponse,
  SampleListResponseSchema,
  type SampleMutationResponse,
  SampleMutationResponseSchema,
  type SampleRead,
} from '@/lib/validation/samples.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';

export type {
  AssayResultCreateRequest,
  AssayResultListResponse,
  AssayResultRead,
  SampleCreateRequest,
  SampleListResponse,
  SampleRead,
} from '@/lib/validation/samples.schema';

export interface SamplesListParams {
  limit?: number;
  offset?: number;
  cursor?: boolean;
  after_id?: string;
}

export interface AssayResultsListParams {
  sample_id?: string;
  metric_code?: string;
  quality?: string;
  limit?: number;
  offset?: number;
  cursor?: boolean;
  after_id?: string;
}

export interface BoundedListResult<T> {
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
  listRun: (runId: string, params?: SamplesListParams) =>
    apiClient.get<SampleListResponse>(`/runs/${encodeURIComponent(runId)}/samples`, {
      params: params as Record<string, string | number | boolean>,
      schema: SampleListResponseSchema,
    }),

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

  create: async (runId: string, request: SampleCreateRequest) => {
    let body: ParsedSampleCreateRequest;
    try {
      body = SampleCreateRequestSchema.parse(request);
    } catch (error) {
      throw new ValidationError('Request validation failed', error);
    }
    return apiClient.post<SampleMutationResponse>(`/runs/${encodeURIComponent(runId)}/samples`, body, {
      schema: SampleMutationResponseSchema,
    });
  },
};

export const assayResultsAPI = {
  listRun: (runId: string, params?: AssayResultsListParams) =>
    apiClient.get<AssayResultListResponse>(`/runs/${encodeURIComponent(runId)}/assay-results`, {
      params: params as Record<string, string | number | boolean>,
      schema: AssayResultListResponseSchema,
    }),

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

  create: async (sampleId: string, request: AssayResultCreateRequest) => {
    let body: ParsedAssayResultCreateRequest;
    try {
      body = AssayResultCreateRequestSchema.parse(request);
    } catch (error) {
      throw new ValidationError('Request validation failed', error);
    }
    return apiClient.post<AssayResultMutationResponse>(
      `/samples/${encodeURIComponent(sampleId)}/assay-results`,
      body,
      { schema: AssayResultMutationResponseSchema }
    );
  },
};
