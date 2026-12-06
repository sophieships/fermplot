import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type OpeningAmountDeclaration = components['schemas']['RunOpeningAmountDeclare'];

export const runOpeningAmountsAPI = {
  list: (runId: string, config: RequestConfig, checkSpecies?: string) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/opening-amounts',
      { params: { path: { run_id: runId }, query: { check_species: checkSpecies } } },
      config
    ),
  declare: (runId: string, body: OpeningAmountDeclaration, key: string) =>
    openapiRequest('put', '/api/runs/{run_id}/opening-amounts', {
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
      body,
    }),
  remove: (runId: string, species: string, key: string) =>
    openapiRequest('delete', '/api/runs/{run_id}/opening-amounts/{species}', {
      params: { path: { run_id: runId, species }, header: { 'Idempotency-Key': key } },
    }),
};
