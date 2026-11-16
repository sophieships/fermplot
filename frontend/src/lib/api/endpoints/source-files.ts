import {
  type LayoutFields,
  type SourceFileInspection,
  SourceFileInspectionSchema,
  type SourceFilePreview,
  SourceFilePreviewSchema,
  type StagedSourceFileReceipt,
  StagedSourceFileReceiptSchema,
} from '@/lib/validation/source-files.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

/** The table to draft from: a workbook's sheet and a one-based header row, null for the proposer's. */
export interface TableChoice {
  sheet: string | null;
  headerRow: number | null;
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
    body: { layout_profile: LayoutFields; timezone: string | null },
    config: RequestConfig = {}
  ) =>
    apiClient.post<SourceFilePreview>(path(id, 'preview'), body, {
      ...config,
      schema: SourceFilePreviewSchema,
    }),
};
