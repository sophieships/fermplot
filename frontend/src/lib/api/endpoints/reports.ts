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
import { checked } from '../checked';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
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
