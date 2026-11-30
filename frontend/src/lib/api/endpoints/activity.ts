import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type ActivityEvent = components['schemas']['ActivityEvent'];
export type ActivityResponse = components['schemas']['ActivityResponse'];

interface ActivityParams {
  limit?: number;
}

export const activityAPI = {
  get: (params?: ActivityParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/activity',
      { params: { query: params } },
      { ...config, params: undefined, schema: undefined }
    ),
};
