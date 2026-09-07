import { z } from 'zod';
import {
  BOARD_PAGE_DEFAULT,
  type BoardDetail,
  BoardDetailSchema,
  type BoardDocument,
  BoardDocumentSchema,
  type BoardPage,
  BoardPageSchema,
  type BoardReceipt,
  BoardReceiptSchema,
  type BoardState,
} from '@/lib/validation/boards.schema';
import {
  type TemplateBindings,
  TemplateBindingsSchema,
  type TemplatePreviewRead,
  TemplatePreviewReadSchema,
  type TemplateRead,
  TemplateReadSchema,
  type TemplatesRead,
  TemplatesReadSchema,
} from '@/lib/validation/artifact-templates.schema';
import { apiClient } from '../client';
import { UnsentRequestError, ValidationError } from '../errors';
import type { RequestConfig } from '../types';

export type BoardListParams = { limit?: number; cursor?: string; state?: BoardState };

/** One board read with the revision `If-Match` must name on its next command. */
export type VersionedBoard = { data: BoardDetail; etag: string };

const ETAG = /^"board:[0-9a-f-]{36}:(0|[1-9][0-9]*)"$/;

/** Refuse a body the server would refuse, before any request carries the command key. */
function checked<S extends z.ZodTypeAny>(schema: S, value: z.input<S>): z.output<S> {
  const parsed = schema.safeParse(value);
  if (!parsed.success) {
    throw new UnsentRequestError('This body is not one the server accepts.', parsed.error.issues);
  }
  return parsed.data;
}

function command(key: string, etag?: string): RequestConfig {
  return {
    headers:
      etag === undefined
        ? { 'Idempotency-Key': key }
        : { 'Idempotency-Key': key, 'If-Match': etag },
    schema: BoardReceiptSchema,
  };
}

export const boardsAPI = {
  list: (params: BoardListParams = {}, config: RequestConfig = {}) =>
    apiClient.get<BoardPage>('/boards', {
      ...config,
      cache: 'no-store',
      params: { limit: params.limit ?? BOARD_PAGE_DEFAULT, ...params },
      schema: BoardPageSchema,
    }),

  get: async (id: string, config: RequestConfig = {}): Promise<VersionedBoard> => {
    const response = await apiClient.getConditional<BoardDetail>(
      `/boards/${encodeURIComponent(id)}`,
      { ...config, cache: 'no-store', schema: BoardDetailSchema }
    );
    if (response.notModified || !response.etag || !ETAG.test(response.etag)) {
      throw new ValidationError('The board response carried no current revision.', null);
    }
    return { data: response.data, etag: response.etag };
  },

  create: async (document: BoardDocument, key: string, config: RequestConfig = {}) =>
    apiClient.post<BoardReceipt>('/boards', checked(BoardDocumentSchema, document), {
      ...config,
      ...command(key),
    }),

  update: async (
    id: string,
    document: BoardDocument,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.put<BoardReceipt>(
      `/boards/${encodeURIComponent(id)}`,
      checked(BoardDocumentSchema, document),
      { ...config, ...command(key, etag) }
    ),

  archive: (id: string, key: string, etag: string, config: RequestConfig = {}) =>
    apiClient.post<BoardReceipt>(`/boards/${encodeURIComponent(id)}/archive`, undefined, {
      ...config,
      ...command(key, etag),
    }),
};

export const templatesAPI = {
  list: (config: RequestConfig = {}) =>
    apiClient.get<TemplatesRead>('/templates', {
      ...config,
      cache: 'no-store',
      schema: TemplatesReadSchema,
    }),

  get: (key: string, config: RequestConfig = {}) =>
    apiClient.get<TemplateRead>(`/templates/${encodeURIComponent(key)}`, {
      ...config,
      cache: 'no-store',
      schema: TemplateReadSchema,
    }),

  preview: async (key: string, bindings: TemplateBindings, config: RequestConfig = {}) =>
    apiClient.post<TemplatePreviewRead>(
      `/templates/${encodeURIComponent(key)}/preview`,
      { bindings: checked(TemplateBindingsSchema, bindings) },
      { ...config, cache: 'no-store', schema: TemplatePreviewReadSchema }
    ),

  instantiate: async (
    key: string,
    bindings: TemplateBindings,
    idempotencyKey: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<BoardReceipt>(
      `/templates/${encodeURIComponent(key)}/instantiate`,
      { bindings: checked(TemplateBindingsSchema, bindings) },
      { ...config, ...command(idempotencyKey) }
    ),
};
