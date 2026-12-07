import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type Species = components['schemas']['SpeciesRead'];

interface SpeciesListParams {
  search?: string;
  name?: string;
  limit?: number;
  offset?: number;
}

export const speciesAPI = {
  list: (params: SpeciesListParams = {}, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/species',
      { params: { query: params } },
      { ...config, params: undefined, schema: undefined }
    ),
};
