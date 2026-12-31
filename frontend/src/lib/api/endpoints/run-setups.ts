import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';

type Schemas = components['schemas'];
export type SetupPreview = Schemas['SetupPreview'];
export type SetupFields = Schemas['SetupFields'];
export type TemplateReceipt = Schemas['TemplateReceipt'];

export const runSetupsAPI = {
  preview: (runId: string, signal: AbortSignal) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/setup',
      { params: { path: { run_id: runId } } },
      { signal }
    ),
  templates: (signal: AbortSignal) => openapiRequest('get', '/api/run-templates', {}, { signal }),
  save: (body: Schemas['TemplateSave'], key: string) =>
    openapiRequest('post', '/api/run-templates', {
      body,
      params: { header: { 'Idempotency-Key': key } },
    }),
  start: (body: Schemas['StartRuns'], key: string) =>
    openapiRequest('post', '/api/runs', { body, params: { header: { 'Idempotency-Key': key } } }),
};
