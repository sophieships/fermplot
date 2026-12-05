import {
  type TemplateBindings,
  TemplateBindingsSchema,
} from '@/lib/validation/artifact-templates.schema';
import {
  BOARD_PAGE_DEFAULT,
  type BoardDocument,
  BoardDocumentSchema,
} from '@/lib/validation/boards.schema';
import { checked } from '../checked';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];

export type BoardState = BoardRead['state'];
export type BoardDetail = Schemas['BoardDetail'];
export type BoardItemRead = Schemas['BoardItemRead'];
export type BoardPage = Schemas['BoardPage'];
export type BoardRead = Schemas['BoardRead'];
export type TemplateRead = Schemas['TemplateRead'];
export type TemplatePreviewRead = Schemas['TemplatePreviewRead'];
export type TemplateSlotRead = Schemas['TemplateSlotRead'];
export type BoardReceipt = Schemas['BoardReceiptRead'];
export type BoardItemOrigin = BoardItemRead['origin'];
export type CitationState = Schemas['BoardCitationRead']['state'];
export type Authorship = BoardRead['authorship'];
export type TemplateSlotType = TemplateSlotRead['slot_type'];

type BoardListParams = { limit?: number; cursor?: string; state?: BoardState; search?: string };

/** One board read with the revision `If-Match` must name on its next command. */
type VersionedBoard = { data: BoardDetail; etag: string };

const ETAG = /^"board:[0-9a-f-]{36}:(0|[1-9][0-9]*)"$/;

function command(key: string, etag?: string) {
  return { 'Idempotency-Key': key, 'If-Match': etag };
}

export const boardsAPI = {
  list: (params: BoardListParams = {}, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/boards',
      {
        cache: 'no-store',
        params: { query: { limit: params.limit ?? BOARD_PAGE_DEFAULT, ...params } },
      },
      { ...config, params: undefined, schema: undefined }
    ),

  get: async (id: string, config: RequestConfig = {}): Promise<VersionedBoard> => {
    const response = await openapiConditional(
      '/api/boards/{board_id}',
      { cache: 'no-store', params: { path: { board_id: id } } },
      { ...config, schema: undefined }
    );
    if (response.notModified || !response.etag || !ETAG.test(response.etag)) {
      throw new ValidationError('The board response carried no current revision.', null);
    }
    return { data: response.data, etag: response.etag };
  },

  create: async (document: BoardDocument, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/boards',
      { params: { header: command(key) }, body: checked(BoardDocumentSchema, document) },
      { ...config, headers: undefined, schema: undefined }
    ),

  update: async (
    id: string,
    document: BoardDocument,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'put',
      '/api/boards/{board_id}',
      {
        params: { path: { board_id: id }, header: command(key, etag) },
        body: checked(BoardDocumentSchema, document),
      },
      { ...config, headers: undefined, schema: undefined }
    ),

  archive: (id: string, key: string, etag: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/boards/{board_id}/archive',
      { params: { path: { board_id: id }, header: command(key, etag) } },
      { ...config, headers: undefined, body: undefined, schema: undefined }
    ),
};

export const templatesAPI = {
  list: (config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/templates',
      { cache: 'no-store' },
      { ...config, schema: undefined }
    ),

  preview: async (key: string, bindings: TemplateBindings, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/templates/{key}/preview',
      {
        cache: 'no-store',
        params: { path: { key } },
        body: { bindings: checked(TemplateBindingsSchema, bindings) },
      },
      { ...config, schema: undefined }
    ),

  instantiate: async (
    key: string,
    bindings: TemplateBindings,
    idempotencyKey: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/templates/{key}/instantiate',
      {
        params: { path: { key }, header: command(idempotencyKey) },
        body: { bindings: checked(TemplateBindingsSchema, bindings) },
      },
      { ...config, headers: undefined, schema: undefined }
    ),
};
