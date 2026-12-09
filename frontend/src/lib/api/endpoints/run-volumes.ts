import { runDataCommandHeaders } from '../entity-tag';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type VolumeDeclaration = Schemas['RunVolumeSourceDeclare'];
export type DeclaredVolume = Schemas['RunVolumeSourceRead'];
export type VolumeSourceRead = Schemas['RunVolumeSourceResponse'];
export type VolumeReceipt = Schemas['RunCommandReceiptRead'];

export const runVolumesAPI = {
  get: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/volume-source',
      { cache: 'no-store', params: { path: { run_id: runId } } },
      config
    ),

  declare: (
    runId: string,
    body: VolumeDeclaration,
    revision: VolumeSourceRead['data_revision'],
    key: string
  ) =>
    openapiRequest('put', '/api/runs/{run_id}/volume-source', {
      params: { path: { run_id: runId }, header: runDataCommandHeaders(runId, revision, key) },
      body,
    }),

  remove: (runId: string, revision: VolumeSourceRead['data_revision'], key: string) =>
    openapiRequest('delete', '/api/runs/{run_id}/volume-source', {
      params: { path: { run_id: runId }, header: runDataCommandHeaders(runId, revision, key) },
    }),
};
