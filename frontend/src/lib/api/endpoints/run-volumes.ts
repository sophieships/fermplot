import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type VolumeDeclaration = Schemas['RunVolumeSourceDeclare'];
export type DeclaredVolume = Schemas['RunVolumeSourceRead'];
export type VolumeReceipt = Schemas['RunCommandReceiptRead'];

export const runVolumesAPI = {
  get: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/volume-source',
      { params: { path: { run_id: runId } } },
      config
    ),

  declare: (runId: string, body: VolumeDeclaration, key: string) =>
    openapiRequest('put', '/api/runs/{run_id}/volume-source', {
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
      body,
    }),

  remove: (runId: string, key: string) =>
    openapiRequest('delete', '/api/runs/{run_id}/volume-source', {
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
    }),
};
