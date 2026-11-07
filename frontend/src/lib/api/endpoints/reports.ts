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
  ReportExportPageSchema,
  ReportExportReadSchema,
  ReportExportReceiptSchema,
  type ReportExportCreate,
  type ReportExportPage,
  type ReportExportRead,
  type ReportExportReceipt,
  type ReportExportState,
} from '@/lib/validation/report-exports.schema';
import { ValidationError } from '../errors';
import { checked } from '../checked';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

type PublicationListParams = { limit?: number; cursor?: string; board_id?: string };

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
  list: (
    publicationId: string,
    params: { state?: readonly ReportExportState[]; limit?: number },
    config: RequestConfig = {}
  ) =>
    apiClient.get<ReportExportPage>(
      `/report-publications/${encodeURIComponent(publicationId)}/exports`,
      { ...config, cache: 'no-store', params, schema: ReportExportPageSchema }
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
