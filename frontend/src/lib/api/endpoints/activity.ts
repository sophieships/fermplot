import { type ActivityResponse, ActivityResponseSchema } from '@/lib/validation/activity.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export interface ActivityParams {
  since?: string;
  until?: string;
}

export const activityAPI = {
  get: (params?: ActivityParams, config: RequestConfig = {}) =>
    apiClient.get<ActivityResponse>('/activity', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: ActivityResponseSchema,
    }),
};
