import {
  type AssayResultCreateRequest,
  AssayResultCreateRequestSchema,
  type AssayResultListResponse,
  AssayResultListResponseSchema,
  type AssayResultRead,
  AssayResultReadSchema,
  type ParsedAssayResultCreateRequest,
  type ParsedSampleCreateRequest,
  type SampleCreateRequest,
  SampleCreateRequestSchema,
  type SampleListResponse,
  SampleListResponseSchema,
  type SampleRead,
  SampleReadSchema,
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
}

export interface AssayResultsListParams {
  sample_id?: string;
  metric_code?: string;
  quality?: string;
  limit?: number;
  offset?: number;
}

export const samplesAPI = {
  listRun: (runId: string, params?: SamplesListParams) =>
    apiClient.get<SampleListResponse>(`/runs/${encodeURIComponent(runId)}/samples`, {
      params: params as Record<string, string | number | boolean>,
      schema: SampleListResponseSchema,
    }),

  create: async (runId: string, request: SampleCreateRequest) => {
    let body: ParsedSampleCreateRequest;
    try {
      body = SampleCreateRequestSchema.parse(request);
    } catch (error) {
      throw new ValidationError('Request validation failed', error);
    }
    return apiClient.post<SampleRead>(`/runs/${encodeURIComponent(runId)}/samples`, body, {
      schema: SampleReadSchema,
    });
  },
};

export const assayResultsAPI = {
  listRun: (runId: string, params?: AssayResultsListParams) =>
    apiClient.get<AssayResultListResponse>(`/runs/${encodeURIComponent(runId)}/assay-results`, {
      params: params as Record<string, string | number | boolean>,
      schema: AssayResultListResponseSchema,
    }),

  create: async (sampleId: string, request: AssayResultCreateRequest) => {
    let body: ParsedAssayResultCreateRequest;
    try {
      body = AssayResultCreateRequestSchema.parse(request);
    } catch (error) {
      throw new ValidationError('Request validation failed', error);
    }
    return apiClient.post<AssayResultRead>(
      `/samples/${encodeURIComponent(sampleId)}/assay-results`,
      body,
      { schema: AssayResultReadSchema }
    );
  },
};
