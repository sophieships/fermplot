import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type SessionCapabilities = components['schemas']['SessionCapabilities'];

export const capabilitiesAPI = {
  get: (config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/capabilities',
      { cache: 'no-store' },
      { ...config, schema: undefined }
    ),
};
