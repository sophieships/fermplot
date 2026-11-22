import { CatalogueStatusSchema } from '@/lib/validation/catalogue-status.schema';
import { apiClient } from '../client';
import type { components } from '../generated/openapi';
import type { RequestConfig } from '../types';

export const catalogueStatusAPI = {
  get: (config: RequestConfig = {}) =>
    apiClient.get<components['schemas']['CatalogueStatus']>('/catalogue-status', {
      ...config,
      schema: CatalogueStatusSchema,
    }),
};
