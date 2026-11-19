import {
  type SourceFileBatch,
  type SourceFileBatchReceipt,
  SourceFileBatchReceiptSchema,
  SourceFileBatchSchema,
  type StagedSourceFileCount,
  StagedSourceFileCountSchema,
  type StagedSourceFilePage,
  StagedSourceFilePageSchema,
} from '@/lib/validation/source-file-batches.schema';
import {
  type SourceFileSplit,
  type SourceFileSplitReceipt,
  SourceFileSplitReceiptSchema,
  SourceFileSplitSchema,
} from '@/lib/validation/source-file-splits.schema';
import {
  type LayoutFields,
  type SourceFileInspection,
  SourceFileInspectionSchema,
  type SourceFilePreview,
  SourceFilePreviewSchema,
  type SourceFileSeries,
  SourceFileSeriesSchema,
  type StagedSourceFileReceipt,
  StagedSourceFileReceiptSchema,
} from '@/lib/validation/source-files.schema';
import type { ChannelRules } from '@/lib/validation/source-profiles.schema';
import type { UploadDestination } from '@/lib/validation/upload-destination.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

/** The table to draft from: a workbook's sheet and a one-based header row, null for the proposer's. */
export interface TableChoice {
  sheet: string | null;
  headerRow: number | null;
}

/** One series and exactly one place it is read into. */
export type SplitRowBody = { series: string } & (
  | { run_id: string }
  | { destination: UploadDestination }
  | { new_run_name: string }
);

export interface SourceFileSplitBody {
  layout_profile: LayoutFields;
  timezone: string | null;
  rows: SplitRowBody[];
  experiment_etags: Record<string, string>;
}

/** One staged file, the zone of its naive times, and at most one place it is read into. */
export interface BatchRowBody {
  source_file_id: string;
  timezone: string | null;
  run_id?: string;
  destination?: UploadDestination;
  new_run_name?: string;
}

export interface SourceFileBatchBody {
  source_profile_revision_id: string;
  rows: BatchRowBody[];
  experiment_etags: Record<string, string>;
}

function batchPath(batchId: string, ...rest: string[]): string {
  return ['/source-file-batches', ...[batchId, ...rest].map(encodeURIComponent)].join('/');
}

function path(id: string, action: string): string {
  return `/source-files/${encodeURIComponent(id)}/${action}`;
}

export const sourceFilesAPI = {
  stage: (file: File, key: string, config: RequestConfig = {}) => {
    const formData = new FormData();
    formData.append('file', file);
    return apiClient.upload<StagedSourceFileReceipt>('/source-files', formData, {
      ...config,
      headers: {
        ...(config.headers as Record<string, string> | undefined),
        'Idempotency-Key': key,
      },
      schema: StagedSourceFileReceiptSchema,
    });
  },

  inspect: (id: string, choice: TableChoice, config: RequestConfig = {}) =>
    apiClient.get<SourceFileInspection>(path(id, 'inspection'), {
      ...config,
      params: { sheet: choice.sheet ?? undefined, header_row: choice.headerRow ?? undefined },
      schema: SourceFileInspectionSchema,
    }),

  preview: (
    id: string,
    body: { layout_profile: LayoutFields; channels: ChannelRules; timezone: string | null },
    config: RequestConfig = {}
  ) =>
    apiClient.post<SourceFilePreview>(path(id, 'preview'), body, {
      ...config,
      schema: SourceFilePreviewSchema,
    }),

  series: (id: string, body: { layout_profile: LayoutFields }, config: RequestConfig = {}) =>
    apiClient.post<SourceFileSeries>(path(id, 'series'), body, {
      ...config,
      schema: SourceFileSeriesSchema,
    }),

  split: (id: string, body: SourceFileSplitBody, key: string, config: RequestConfig = {}) =>
    apiClient.post<SourceFileSplitReceipt>(path(id, 'split'), body, {
      ...config,
      headers: {
        ...(config.headers as Record<string, string> | undefined),
        'Idempotency-Key': key,
      },
      schema: SourceFileSplitReceiptSchema,
    }),

  readSplit: (splitId: string, config: RequestConfig = {}) =>
    apiClient.get<SourceFileSplit>(`/source-file-splits/${encodeURIComponent(splitId)}`, {
      ...config,
      schema: SourceFileSplitSchema,
    }),

  list: (
    params: { source_profile_revision_id: string; limit: number; cursor?: string },
    config: RequestConfig = {}
  ) =>
    apiClient.get<StagedSourceFilePage>('/source-files', {
      ...config,
      params,
      cache: 'no-store',
      schema: StagedSourceFilePageSchema,
    }),

  count: (params: { source_profile_revision_id: string }, config: RequestConfig = {}) =>
    apiClient.get<StagedSourceFileCount>('/source-files/count', {
      ...config,
      params,
      cache: 'no-store',
      schema: StagedSourceFileCountSchema,
    }),

  planBatch: (body: SourceFileBatchBody, key: string, config: RequestConfig = {}) =>
    apiClient.post<SourceFileBatchReceipt>('/source-file-batches', body, {
      ...config,
      headers: {
        ...(config.headers as Record<string, string> | undefined),
        'Idempotency-Key': key,
      },
      schema: SourceFileBatchReceiptSchema,
    }),

  ingestBatch: (batchId: string, config: RequestConfig = {}) =>
    apiClient.post<SourceFileBatch>(batchPath(batchId, 'ingest'), undefined, {
      ...config,
      schema: SourceFileBatchSchema,
    }),

  readBatch: (batchId: string, config: RequestConfig = {}) =>
    apiClient.get<SourceFileBatch>(batchPath(batchId), {
      ...config,
      cache: 'no-store',
      schema: SourceFileBatchSchema,
    }),
};
