import { z } from 'zod';
import {
  PUBLICATION_PAGE_DEFAULT,
  type ReportPublicationDetail,
  ReportPublicationDetailSchema,
  type ReportPublicationPage,
  ReportPublicationPageSchema,
  type ReportPublicationReceipt,
  ReportPublicationReceiptSchema,
  type ReportPublishRequest,
  ReportPublishRequestSchema,
} from '@/lib/validation/reports.schema';
import {
  ReportExportCreateSchema,
  ReportExportReadSchema,
  ReportExportReceiptSchema,
  type ReportExportCreate,
  type ReportExportRead,
  type ReportExportReceipt,
} from '@/lib/validation/report-exports.schema';
import { UnsentRequestError, ValidationError } from '../errors';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export type PublicationListParams = { limit?: number; cursor?: string; board_id?: string };

export const reportsAPI = {
  list: (params: PublicationListParams = {}, config: RequestConfig = {}) =>
    apiClient.get<ReportPublicationPage>('/report-publications', {
      ...config,
      cache: 'no-store',
      params: { limit: params.limit ?? PUBLICATION_PAGE_DEFAULT, ...params },
      schema: ReportPublicationPageSchema,
    }),

  get: async (id: string, config: RequestConfig = {}) => {
    const response = await apiClient.getConditional<ReportPublicationDetail>(
      `/report-publications/${encodeURIComponent(id)}`,
      { ...config, cache: 'no-store', schema: ReportPublicationDetailSchema }
    );
    if (response.notModified || response.etag !== `"report_publication:${id}:1"`) {
      throw new ValidationError('The edition response carried no immutable revision.', null);
    }
    return { data: response.data, etag: response.etag };
  },

  publish: async (
    boardId: string,
    request: ReportPublishRequest,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<ReportPublicationReceipt>(
      `/boards/${encodeURIComponent(boardId)}/publish`,
      checked(ReportPublishRequestSchema, request),
      {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: ReportPublicationReceiptSchema,
      }
    ),
};

function checked<S extends z.ZodTypeAny>(schema: S, value: z.input<S>): z.output<S> {
  const parsed = schema.safeParse(value);
  if (!parsed.success)
    throw new UnsentRequestError('This review is not one the server accepts.', parsed.error.issues);
  return parsed.data;
}

export const reportExportsAPI = {
  create: async (
    id: string,
    body: ReportExportCreate,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<ReportExportReceipt>(
      `/report-publications/${encodeURIComponent(id)}/exports`,
      checked(ReportExportCreateSchema, body),
      {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: ReportExportReceiptSchema,
      }
    ),
  get: (id: string, config: RequestConfig = {}) =>
    apiClient.get<ReportExportRead>(`/report-exports/${encodeURIComponent(id)}`, {
      ...config,
      cache: 'no-store',
      schema: ReportExportReadSchema,
    }),
  content: (id: string, config: RequestConfig = {}) =>
    apiClient.getBlob(`/report-exports/${encodeURIComponent(id)}/content`, {
      ...config,
      cache: 'no-store',
    }),
};
