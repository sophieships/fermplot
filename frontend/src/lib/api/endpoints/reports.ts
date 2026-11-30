import { z } from 'zod';
import {
  PUBLICATION_PAGE_DEFAULT,
  type PublicationManifest,
  PublicationManifestSchema,
  type ReportPublishRequest,
  ReportPublishRequestSchema,
} from '@/lib/validation/reports.schema';
import { checked } from '../checked';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type PublicationSourceStatus = Schemas['PublicationSourceStatus'];
export type ReportPublicationPage = Schemas['ReportPublicationPage'];
export type ReportPublicationReceipt = Schemas['ReportPublicationReceiptRead'];
export type ReportPublicationDetail = Schemas['ReportPublicationDetail'];

const ReportManifestChecks = z.looseObject({ manifest: PublicationManifestSchema });

type PublicationListParams = { limit?: number; cursor?: string; board_id?: string };

export const reportsAPI = {
  list: (params: PublicationListParams = {}, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/report-publications',
      {
        cache: 'no-store',
        params: { query: { limit: params.limit ?? PUBLICATION_PAGE_DEFAULT, ...params } },
      },
      { ...config, params: undefined, schema: undefined }
    ),

  get: async (id: string, config: RequestConfig = {}) => {
    const response = await openapiConditional(
      '/api/report-publications/{publication_id}',
      { cache: 'no-store', params: { path: { publication_id: id } } },
      { ...config, schema: ReportManifestChecks }
    );
    if (response.notModified || response.etag !== `"report_publication:${id}:1"`) {
      throw new ValidationError('The edition response carried no immutable revision.', null);
    }
    return {
      data: response.data as ReportPublicationDetail & { manifest: PublicationManifest },
      etag: response.etag,
    };
  },

  publish: async (
    boardId: string,
    request: ReportPublishRequest,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/boards/{board_id}/publish',
      {
        params: {
          path: { board_id: boardId },
          header: { 'Idempotency-Key': key, 'If-Match': etag },
        },
        body: checked(ReportPublishRequestSchema, request),
      },
      { ...config, headers: undefined, schema: undefined }
    ),
};
