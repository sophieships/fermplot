import { z } from 'zod';
import {
  ARTIFACT_PAGE_DEFAULT,
  type ArtifactKindName,
  type ArtifactRequestState,
  type ArtifactSpec,
  ArtifactSpecSchema,
  type PreparationMode,
} from '@/lib/validation/artifacts.schema';
import { DigestSchema } from '@/lib/validation/common.schema';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import { type StoredWarnings, StoredWarningsSchema } from '../stored-warnings';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];

export type ArtifactState = ArtifactRead['state'];
export type ArtifactChoiceEvidence = Schemas['ArtifactChoiceEvidence'];
export type DataState = ArtifactFreshness['data_state'];
export type ArtifactAttribution = Schemas['ArtifactAttribution'];
export type ArtifactDependencyRead = Schemas['ArtifactDependencyRead'];
export type ArtifactDetail = Omit<Schemas['ArtifactDetail'], 'head_materialization'> & {
  head_materialization: ArtifactMaterializationRead | null;
};
export type ArtifactFreshness = Schemas['ArtifactFreshness'];
export type ArtifactKindsRead = Schemas['ArtifactKindsRead'];
export type ArtifactMaterializationRead = Omit<
  Schemas['ArtifactMaterializationRead'],
  'warnings'
> & {
  warnings: StoredWarnings;
};
export type ArtifactPage = Schemas['ArtifactPage'];
export type ArtifactPreviewRead = Omit<Schemas['ArtifactPreviewRead'], 'warnings'> & {
  warnings: StoredWarnings;
};
export type ArtifactRead = Schemas['ArtifactRead'];
export type ArtifactRequestPage = Schemas['ArtifactRequestPage'];
export type ArtifactRequestRead = Schemas['ArtifactRequestRead'];
export type ArtifactScope = Schemas['ArtifactScope'];
export type ArtifactVersionRead = Schemas['ArtifactVersionRead'];
export type ArtifactReceipt = Schemas['ArtifactReceiptRead'];

type ArtifactPageParams = {
  limit?: number;
  cursor?: string;
};

/** `state` and `kind` narrow the statement; `freshness` narrows the computed data state. */
type ArtifactListParams = ArtifactPageParams & {
  state?: ArtifactState;
  kind?: ArtifactKindName;
  freshness?: DataState;
  search?: string;
};

type ArtifactRequestListParams = {
  limit?: number;
  cursor?: string;
  artifact_id?: string;
  state?: ArtifactRequestState;
};

/** One artifact read with the revision `If-Match` must name on its next command. */
type VersionedArtifact = { data: ArtifactDetail; etag: string };

const ETAG = /^"artifact:[0-9a-f-]{36}:(0|[1-9][0-9]*)"$/;

function command(key: string, etag?: string) {
  return { 'Idempotency-Key': key, 'If-Match': etag };
}

const MaterializationChecks = z.looseObject({
  warnings: StoredWarningsSchema,
  input_manifest: z
    .looseObject({
      catalog_fingerprint: DigestSchema.nullish(),
      dependencies: z.array(z.looseObject({ source_sha256: DigestSchema.nullish() })).optional(),
    })
    .optional(),
});
const DetailChecks = z.looseObject({ head_materialization: MaterializationChecks.nullish() });
const PreviewChecks = z.looseObject({ warnings: StoredWarningsSchema });

export const artifactsAPI = {
  kinds: (config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/artifact-kinds',
      { cache: 'no-store' },
      { ...config, schema: undefined }
    ),

  list: (params: ArtifactListParams = {}, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/artifacts',
      {
        cache: 'no-store',
        params: { query: { limit: params.limit ?? ARTIFACT_PAGE_DEFAULT, ...params } },
      },
      { ...config, params: undefined, schema: undefined }
    ),

  get: async (id: string, config: RequestConfig = {}): Promise<VersionedArtifact> => {
    const response = await openapiConditional(
      '/api/artifacts/{artifact_id}',
      { cache: 'no-store', params: { path: { artifact_id: id } } },
      { ...config, schema: DetailChecks }
    );
    if (response.notModified || !response.etag || !ETAG.test(response.etag)) {
      throw new ValidationError('The artifact response carried no current revision.', null);
    }
    return { data: response.data as ArtifactDetail, etag: response.etag };
  },

  versions: (id: string, params: ArtifactPageParams = {}, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/artifacts/{artifact_id}/versions',
      {
        cache: 'no-store',
        params: {
          path: { artifact_id: id },
          query: { limit: params.limit ?? ARTIFACT_PAGE_DEFAULT, ...params },
        },
      },
      { ...config, params: undefined, schema: undefined }
    ),

  materialization: (id: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/artifact-materializations/{materialization_id}',
      { cache: 'no-store', params: { path: { materialization_id: id } } },
      { ...config, schema: MaterializationChecks }
    ) as Promise<ArtifactMaterializationRead>,

  preview: (spec: ArtifactSpec, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/artifacts/preview',
      { cache: 'no-store', body: { spec: ArtifactSpecSchema.parse(spec) } },
      { ...config, schema: PreviewChecks }
    ) as Promise<ArtifactPreviewRead>,

  create: (
    spec: ArtifactSpec,
    preparation: PreparationMode,
    key: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/artifacts',
      {
        params: { header: command(key) },
        body: { spec: ArtifactSpecSchema.parse(spec), preparation },
      },
      { ...config, headers: undefined, schema: undefined }
    ),

  addVersion: (
    id: string,
    spec: ArtifactSpec,
    preparation: PreparationMode,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/artifacts/{artifact_id}/versions',
      {
        params: { path: { artifact_id: id }, header: command(key, etag) },
        body: { spec: ArtifactSpecSchema.parse(spec), preparation },
      },
      { ...config, headers: undefined, schema: undefined }
    ),

  refresh: (
    id: string,
    preparation: PreparationMode,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/artifacts/{artifact_id}/refresh',
      { params: { path: { artifact_id: id }, header: command(key, etag) }, body: { preparation } },
      { ...config, headers: undefined, schema: undefined }
    ),

  archive: (id: string, key: string, etag: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/artifacts/{artifact_id}/archive',
      { params: { path: { artifact_id: id }, header: command(key, etag) } },
      { ...config, headers: undefined, body: undefined, schema: undefined }
    ),

  requests: (params: ArtifactRequestListParams = {}, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/artifact-materialization-requests',
      {
        cache: 'no-store',
        params: { query: { limit: params.limit ?? ARTIFACT_PAGE_DEFAULT, ...params } },
      },
      { ...config, params: undefined, schema: undefined }
    ),

  request: (id: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/artifact-materialization-requests/{request_id}',
      { cache: 'no-store', params: { path: { request_id: id } } },
      { ...config, schema: undefined }
    ),

  cancelRequest: (id: string, key: string, etag: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/artifact-materialization-requests/{request_id}/cancel',
      { params: { path: { request_id: id }, header: command(key, etag) } },
      { ...config, headers: undefined, body: undefined, schema: undefined }
    ),
};
