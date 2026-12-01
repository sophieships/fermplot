import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type UnitSummary = components['schemas']['UnitResponse'];

export const unitsAPI = {
  list: (config: RequestConfig = {}) =>
    openapiRequest('get', '/api/units', {}, { ...config, schema: undefined }),
};
