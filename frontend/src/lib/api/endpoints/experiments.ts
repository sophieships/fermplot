import {
  type Experiment,
  type ExperimentListResponse,
  ExperimentListResponseSchema,
  ExperimentSchema,
  type ExperimentStatusFilter,
} from '@/lib/validation/experiments.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export type {
  Experiment,
  ExperimentListResponse,
  ExperimentStatusFilter,
} from '@/lib/validation/experiments.schema';

export interface ExperimentsListParams {
  status?: ExperimentStatusFilter;
  search?: string;
  limit?: number;
  offset?: number;
}

export const experimentsAPI = {
  list: (params?: ExperimentsListParams, config: RequestConfig = {}) =>
    apiClient.get<ExperimentListResponse>('/experiments', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: ExperimentListResponseSchema,
    }),

  get: (experimentId: string, config: RequestConfig = {}) =>
    apiClient.get<Experiment>(`/experiments/${encodeURIComponent(experimentId)}`, {
      ...config,
      schema: ExperimentSchema,
    }),
};
