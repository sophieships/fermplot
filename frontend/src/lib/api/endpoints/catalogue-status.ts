import { type CatalogueStatus, CatalogueStatusSchema } from '@/lib/validation/catalogue-status.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const catalogueStatusAPI = {
  get: (config: RequestConfig = {}) =>
    apiClient.get<CatalogueStatus>('/catalogue-status', {
      ...config,
      schema: CatalogueStatusSchema,
    }),
};
