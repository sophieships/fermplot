import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type DataSourceReceipt = components['schemas']['RunCommandReceiptRead'];
export type RunDataSource = components['schemas']['RunDataSourceRead'];
export type RunDataSourceListResponse = components['schemas']['RunDataSourceListResponse'];

export const dataSourcesAPI = {
  listForRun: (
    runId: string,
    params: { limit: number; offset: number },
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/data-sources',
      { params: { path: { run_id: runId }, query: params } },
      { ...config, params: undefined }
    ),

  declareClockAlignment: (dataSourceId: string, key: string) =>
    openapiRequest('put', '/api/data-sources/{data_source_id}/clock-alignment', {
      params: { path: { data_source_id: dataSourceId }, header: { 'Idempotency-Key': key } },
      body: { kind: 'run_zero' },
    }),

  withdrawClockAlignment: (dataSourceId: string, key: string) =>
    openapiRequest('delete', '/api/data-sources/{data_source_id}/clock-alignment', {
      params: { path: { data_source_id: dataSourceId }, header: { 'Idempotency-Key': key } },
    }),
};
