import {
  type SpeciesListResponse,
  SpeciesListResponseSchema,
} from '@/lib/validation/species.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

interface SpeciesListParams {
  search?: string;
  limit?: number;
  offset?: number;
}

export const speciesAPI = {
  list: (params: SpeciesListParams = {}, config: RequestConfig = {}) =>
    apiClient.get<SpeciesListResponse>('/species', {
      ...config,
      params: { ...params },
      schema: SpeciesListResponseSchema,
    }),
};
