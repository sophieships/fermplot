import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type Organism = components['schemas']['OrganismRead'];
export type OrganismListResponse = components['schemas']['OrganismListResponse'];
export type DryWeightFactor = components['schemas']['DryWeightFactorRead'];
export type DryWeightFactorsResponse = components['schemas']['DryWeightFactorsResponse'];

interface OrganismsListParams {
  limit?: number;
  offset?: number;
}

export const organismsAPI = {
  list: (params: OrganismsListParams = {}, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/organisms',
      { params: { query: params } },
      { ...config, params: undefined, schema: undefined }
    ),

  dryWeightFactors: (organismCode: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/organisms/{organism_code}/dry-weight-factors',
      { params: { path: { organism_code: organismCode } } },
      { ...config, workspaceId: null }
    ),
};
