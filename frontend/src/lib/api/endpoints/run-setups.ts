import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';

type Schemas = components['schemas'];
export type SetupPreview = Schemas['SetupPreview'];
export type SetupFields = Schemas['SetupFields'];
export type TemplateReceipt = Schemas['TemplateReceipt'];

export type DraftFields = Schemas['DraftFields'];
export const runSetupsAPI = {
  async vessels(signal: AbortSignal) {
    const rows: Schemas['VesselRead'][] = [];
    let cursor: string | undefined;
    do {
      const page = await openapiRequest(
        'get',
        '/api/vessels',
        { params: { query: { limit: 100, cursor } } },
        { signal }
      );
      rows.push(...page.items);
      cursor = page.next_cursor ?? undefined;
    } while (cursor);
    return rows;
  },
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
  remove: ({ id, digest }: SetupPreview['source'], key: string) =>
    openapiRequest('delete', '/api/run-templates/{template_id}', {
      params: { path: { template_id: id }, query: { digest }, header: { 'Idempotency-Key': key } },
    }),
  start: (body: Schemas['StartRuns'], key: string) =>
    openapiRequest('post', '/api/runs', { body, params: { header: { 'Idempotency-Key': key } } }),
};
