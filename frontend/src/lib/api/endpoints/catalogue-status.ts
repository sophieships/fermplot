import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export const catalogueStatusAPI = {
  get: (config: RequestConfig = {}) => openapiRequest('get', '/api/catalogue-status', {}, config),
};
