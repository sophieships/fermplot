import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';
import { requireVersionedPage } from './experiment-design';

type Schemas = components['schemas'];
export type AnalysisPlanRead = Schemas['AnalysisPlanRead'];
export type AnalysisPlanRevision = Schemas['AnalysisPlanRevisionRead'];
export type AnalysisPlanRevise = Schemas['AnalysisPlanRevise'];

const path = '/api/experiments/{experiment_id}/analysis-plan';

export const experimentAnalysisPlanAPI = {
  get: async (id: string, query: { limit: number; offset: number }, config: RequestConfig = {}) =>
    requireVersionedPage(
      id,
      await openapiConditional(path, { params: { path: { experiment_id: id }, query } }, config),
      'The analysis plan did not include a current experiment revision.'
    ),
  revise: (id: string, body: AnalysisPlanRevise, key: string, etag: string) =>
    openapiRequest('put', path, {
      body,
      params: {
        path: { experiment_id: id },
        header: { 'If-Match': etag, 'Idempotency-Key': key },
      },
    }),
};
