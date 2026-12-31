import { z } from 'zod';
import { DatetimeSchema } from '@/lib/validation/common.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type DataSourceReceipt = components['schemas']['RunCommandReceiptRead'];
export type RunDataSource = components['schemas']['RunDataSourceRead'];
export type RunDataSourceListResponse = components['schemas']['RunDataSourceListResponse'];

const ClockAlignmentOffsets = z.looseObject({
  data_sources: z.array(
    z.looseObject({ clock_alignment: z.looseObject({ declared_at: DatetimeSchema }).nullable() })
  ),
});

export const dataSourcesAPI = {
  listForRun: (
    runId: string,
    params: { limit: number; offset: number; omission_offset?: number },
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/data-sources',
      { params: { path: { run_id: runId }, query: params } },
      { ...config, params: undefined, schema: ClockAlignmentOffsets }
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

  applyChannelRules: (
    dataSourceId: string,
    revisionId: string,
    key: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/data-sources/{data_source_id}/channel-rules',
      {
        params: { path: { data_source_id: dataSourceId }, header: { 'Idempotency-Key': key } },
        body: { source_profile_revision_id: revisionId },
      },
      config
    ),
};
