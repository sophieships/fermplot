import {
  type OrganismListResponse,
  OrganismListResponseSchema,
} from '@/lib/validation/organisms.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

interface OrganismsListParams {
  limit?: number;
  offset?: number;
}

export const organismsAPI = {
  list: (params: OrganismsListParams = {}, config: RequestConfig = {}) =>
    apiClient.get<OrganismListResponse>('/organisms', {
      ...config,
      params: { ...params },
      schema: OrganismListResponseSchema,
    }),
};
