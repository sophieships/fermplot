import {
  type DataSourceReceipt,
  DataSourceReceiptSchema,
  type RunDataSourceListResponse,
  RunDataSourceListResponseSchema,
} from '@/lib/validation/data-sources.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

function alignmentPath(dataSourceId: string): string {
  return `/data-sources/${encodeURIComponent(dataSourceId)}/clock-alignment`;
}

function command(key: string): RequestConfig {
  return { headers: { 'Idempotency-Key': key }, schema: DataSourceReceiptSchema };
}

export const dataSourcesAPI = {
  listForRun: (
    runId: string,
    params: { limit: number; offset: number },
    config: RequestConfig = {}
  ) =>
    apiClient.get<RunDataSourceListResponse>(`/runs/${encodeURIComponent(runId)}/data-sources`, {
      ...config,
      params,
      schema: RunDataSourceListResponseSchema,
    }),

  declareClockAlignment: (dataSourceId: string, key: string) =>
    apiClient.put<DataSourceReceipt>(
      alignmentPath(dataSourceId),
      { kind: 'run_zero' },
      command(key)
    ),

  withdrawClockAlignment: (dataSourceId: string, key: string) =>
    apiClient.delete<DataSourceReceipt>(alignmentPath(dataSourceId), command(key)),
};
