import {
  type AnalysisRunListResponse,
  AnalysisRunListResponseSchema,
} from '@/lib/validation/analysis.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

interface AnalysisRunsListParams {
  run_id?: string;
  limit?: number;
  offset?: number;
}

export const analysisAPI = {
  list: (params?: AnalysisRunsListParams, config: RequestConfig = {}) =>
    apiClient.get<AnalysisRunListResponse>('/analysis-runs', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: AnalysisRunListResponseSchema,
    }),
};
