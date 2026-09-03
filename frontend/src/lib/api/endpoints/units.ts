import { type UnitListResponse, UnitListResponseSchema } from '@/lib/validation/units.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const unitsAPI = {
  list: (config: RequestConfig = {}) =>
    apiClient.get<UnitListResponse>('/units', { ...config, schema: UnitListResponseSchema }),
};
