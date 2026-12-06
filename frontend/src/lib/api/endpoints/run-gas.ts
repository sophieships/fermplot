import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type GasSourceDeclaration = Schemas['RunGasSourceDeclare-Input'];
export type GasSeries = Schemas['GasSeries'];
export type GasInput = Schemas['SpecInput-Input'];

export const runGasAPI = {
  getSource: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/gas-source',
      { params: { path: { run_id: runId } } },
      config
    ),

  get: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/gas-series',
      { params: { path: { run_id: runId } } },
      config
    ),

  declare: (runId: string, body: GasSourceDeclaration, key: string) =>
    openapiRequest('put', '/api/runs/{run_id}/gas-source', {
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
      body,
    }),
};
