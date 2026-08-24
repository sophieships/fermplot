import { type ActivityResponse, ActivityResponseSchema } from '@/lib/validation/activity.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export interface ActivityParams {
  /** Inclusive ISO-8601 lower bound; the server defaults it to a 14-day window. */
  since?: string;
  /** Inclusive ISO-8601 upper bound; the server defaults it to now. */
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
