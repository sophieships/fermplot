import { type ActivityResponse, ActivityResponseSchema } from '@/lib/validation/activity.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

interface ActivityParams {
  limit?: number;
}

export const activityAPI = {
  get: (params?: ActivityParams, config: RequestConfig = {}) =>
    apiClient.get<ActivityResponse>('/activity', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: ActivityResponseSchema,
    }),
};
