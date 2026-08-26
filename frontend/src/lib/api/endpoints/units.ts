import { type UnitListResponse, UnitListResponseSchema } from '@/lib/validation/units.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const unitsAPI = {
  /**
   * Every unit the reference holds, unpaged — the route returns them all and there are a
   * few dozen. Units are global, not workspace-owned, so one read serves every workspace.
   */
  list: (config: RequestConfig = {}) =>
    apiClient.get<UnitListResponse>('/units', { ...config, schema: UnitListResponseSchema }),
};
