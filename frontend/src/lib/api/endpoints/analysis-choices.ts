import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type AnalysisChoicesRead = components['schemas']['AnalysisChoicesRead'];

export const analysisChoicesAPI = {
  list: (config: RequestConfig = {}) =>
    openapiRequest('get', '/api/analysis-choices', {}, { ...config, schema: undefined }),
};
