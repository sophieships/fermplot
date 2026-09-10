import {
  type ArtifactDetail,
  ArtifactDetailSchema,
  type ArtifactKindName,
  type ArtifactKindsRead,
  ArtifactKindsReadSchema,
  type ArtifactMaterializationRead,
  ArtifactMaterializationReadSchema,
  type ArtifactPage,
  ArtifactPageSchema,
  ARTIFACT_PAGE_DEFAULT,
  type ArtifactPreviewRead,
  ArtifactPreviewReadSchema,
  type ArtifactReceipt,
  ArtifactReceiptSchema,
  type ArtifactRequestPage,
  ArtifactRequestPageSchema,
  type ArtifactRequestRead,
  ArtifactRequestReadSchema,
  type ArtifactRequestState,
  ArtifactSpecSchema,
  type ArtifactSpec,
  type ArtifactState,
  type ArtifactVersionPage,
  ArtifactVersionPageSchema,
  type DataState,
  type PreparationMode,
} from '@/lib/validation/artifacts.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { RequestConfig } from '../types';

export type ArtifactPageParams = {
  limit?: number;
  cursor?: string;
};

/** `state` and `kind` narrow the statement; `freshness` narrows the computed data state. */
export type ArtifactListParams = ArtifactPageParams & {
  state?: ArtifactState;
  kind?: ArtifactKindName;
  freshness?: DataState;
};

export type ArtifactRequestListParams = {
  limit?: number;
  cursor?: string;
  artifact_id?: string;
  state?: ArtifactRequestState;
};

/** One artifact read with the revision `If-Match` must name on its next command. */
export type VersionedArtifact = { data: ArtifactDetail; etag: string };

const ETAG = /^"artifact:[0-9a-f-]{36}:(0|[1-9][0-9]*)"$/;

function command(key: string, etag?: string): RequestConfig {
  return {
    headers: etag === undefined ? { 'Idempotency-Key': key } : { 'Idempotency-Key': key, 'If-Match': etag },
    schema: ArtifactReceiptSchema,
  };
}

export const artifactsAPI = {
  kinds: (config: RequestConfig = {}) =>
    apiClient.get<ArtifactKindsRead>('/artifact-kinds', {
      ...config,
      cache: 'no-store',
      schema: ArtifactKindsReadSchema,
    }),

  list: (params: ArtifactListParams = {}, config: RequestConfig = {}) =>
    apiClient.get<ArtifactPage>('/artifacts', {
      ...config,
      cache: 'no-store',
      params: { limit: params.limit ?? ARTIFACT_PAGE_DEFAULT, ...params },
      schema: ArtifactPageSchema,
    }),

  get: async (id: string, config: RequestConfig = {}): Promise<VersionedArtifact> => {
    const response = await apiClient.getConditional<ArtifactDetail>(
      `/artifacts/${encodeURIComponent(id)}`,
      { ...config, cache: 'no-store', schema: ArtifactDetailSchema }
    );
    if (response.notModified || !response.etag || !ETAG.test(response.etag)) {
      throw new ValidationError('The artifact response carried no current revision.', null);
    }
    return { data: response.data, etag: response.etag };
  },

  versions: (id: string, params: ArtifactPageParams = {}, config: RequestConfig = {}) =>
    apiClient.get<ArtifactVersionPage>(`/artifacts/${encodeURIComponent(id)}/versions`, {
      ...config,
      cache: 'no-store',
      params: { limit: params.limit ?? ARTIFACT_PAGE_DEFAULT, ...params },
      schema: ArtifactVersionPageSchema,
    }),

  materialization: (id: string, config: RequestConfig = {}) =>
    apiClient.get<ArtifactMaterializationRead>(
      `/artifact-materializations/${encodeURIComponent(id)}`,
      { ...config, cache: 'no-store', schema: ArtifactMaterializationReadSchema }
    ),

  preview: (spec: ArtifactSpec, config: RequestConfig = {}) =>
    apiClient.post<ArtifactPreviewRead>(
      '/artifacts/preview',
      { spec: ArtifactSpecSchema.parse(spec) },
      { ...config, cache: 'no-store', schema: ArtifactPreviewReadSchema }
    ),

  create: (
    spec: ArtifactSpec,
    preparation: PreparationMode,
    key: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<ArtifactReceipt>(
      '/artifacts',
      { spec: ArtifactSpecSchema.parse(spec), preparation },
      { ...config, ...command(key) }
    ),

  addVersion: (
    id: string,
    spec: ArtifactSpec,
    preparation: PreparationMode,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<ArtifactReceipt>(
      `/artifacts/${encodeURIComponent(id)}/versions`,
      { spec: ArtifactSpecSchema.parse(spec), preparation },
      { ...config, ...command(key, etag) }
    ),

  refresh: (
    id: string,
    preparation: PreparationMode,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<ArtifactReceipt>(
      `/artifacts/${encodeURIComponent(id)}/refresh`,
      { preparation },
      { ...config, ...command(key, etag) }
    ),

  archive: (id: string, key: string, etag: string, config: RequestConfig = {}) =>
    apiClient.post<ArtifactReceipt>(`/artifacts/${encodeURIComponent(id)}/archive`, undefined, {
      ...config,
      ...command(key, etag),
    }),

  requests: (params: ArtifactRequestListParams = {}, config: RequestConfig = {}) =>
    apiClient.get<ArtifactRequestPage>('/artifact-materialization-requests', {
      ...config,
      cache: 'no-store',
      params: { limit: params.limit ?? ARTIFACT_PAGE_DEFAULT, ...params },
      schema: ArtifactRequestPageSchema,
    }),

  request: (id: string, config: RequestConfig = {}) =>
    apiClient.get<ArtifactRequestRead>(
      `/artifact-materialization-requests/${encodeURIComponent(id)}`,
      { ...config, cache: 'no-store', schema: ArtifactRequestReadSchema }
    ),

  cancelRequest: (id: string, key: string, config: RequestConfig = {}) =>
    apiClient.post<ArtifactReceipt>(
      `/artifact-materialization-requests/${encodeURIComponent(id)}/cancel`,
      undefined,
      { ...config, ...command(key) }
    ),
};
