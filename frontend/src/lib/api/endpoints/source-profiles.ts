import type { LayoutFields } from '@/lib/validation/source-files.schema';
import {
  type ChannelRules,
  SourceProfileOffsets,
  SourceProfilePageOffsets,
  SourceProfileRevisionOffsets,
} from '@/lib/validation/source-profiles.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';
import { parseProfileDocument } from './source-files';

type Schemas = components['schemas'];

export type SourceProfile = Schemas['SourceProfileRead'];
export type SourceProfileReference = Schemas['SourceProfileReference'];
export type SourceProfilePage = Schemas['SourceProfilePage'];
export type SourceProfileRevision = Awaited<ReturnType<typeof sourceProfilesAPI.revision>>;
export type SourceProfileReceipt = Schemas['SourceProfileReceiptRead'];
export type PinnedSource = Schemas['SourceProfilePinnedSource'];

/** A layout and channel rules proposed on a staged example file, previewed in its zone. */
export interface SourceProfileProposal {
  source_file_id: string;
  sample_order?: Schemas['SampleOrder'] | null;
  timezone: string | null;
  layout: LayoutFields;
  channels: ChannelRules;
}

export function sourceProfileEtag(profile: Pick<SourceProfile, 'id' | 'record_revision'>): string {
  return `"source_profile:${profile.id}:${profile.record_revision}"`;
}

export const sourceProfilesAPI = {
  list: (params: { limit: number; cursor?: string }, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/source-profiles',
      { params: { query: params }, cache: 'no-store' },
      { ...config, params: undefined, schema: SourceProfilePageOffsets }
    ),

  get: (profileId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/source-profiles/{profile_id}',
      { params: { path: { profile_id: profileId } }, cache: 'no-store' },
      { ...config, schema: SourceProfileOffsets }
    ),

  revision: async (profileId: string, revisionId: string, config: RequestConfig = {}) => {
    const revision = await openapiRequest(
      'get',
      '/api/source-profiles/{profile_id}/revisions/{revision_id}',
      { params: { path: { profile_id: profileId, revision_id: revisionId } } },
      { ...config, schema: SourceProfileRevisionOffsets }
    );
    return revision && parseProfileDocument(revision);
  },

  listPinnedSources: (
    profileId: string,
    revisionId: string,
    query: { limit: number; offset: number },
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/source-profiles/{profile_id}/revisions/{revision_id}/sources',
      {
        params: { path: { profile_id: profileId, revision_id: revisionId }, query },
      },
      config
    ),

  create: (
    body: SourceProfileProposal & { name: string },
    key: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/source-profiles',
      {
        params: { header: { 'Idempotency-Key': key } },
        body,
        headers: { 'Content-Type': 'application/json' },
      },
      config
    ),

  propose: (
    profileId: string,
    body: SourceProfileProposal,
    etag: string,
    key: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/source-profiles/{profile_id}/revisions',
      {
        params: {
          path: { profile_id: profileId },
          header: { 'Idempotency-Key': key, 'If-Match': etag },
        },
        body,
        headers: { 'Content-Type': 'application/json' },
      },
      config
    ),

  approve: (
    profileId: string,
    revisionId: string,
    body: { preview_digest: string; source_file_id: string },
    key: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/source-profiles/{profile_id}/revisions/{revision_id}/approve',
      {
        params: {
          path: { profile_id: profileId, revision_id: revisionId },
          header: { 'Idempotency-Key': key },
        },
        body,
        headers: { 'Content-Type': 'application/json' },
      },
      config
    ),

  reject: (profileId: string, revisionId: string, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/source-profiles/{profile_id}/revisions/{revision_id}/reject',
      {
        params: {
          path: { profile_id: profileId, revision_id: revisionId },
          header: { 'Idempotency-Key': key },
        },
      },
      { ...config, body: undefined }
    ),

  retire: (profileId: string, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/source-profiles/{profile_id}/retire',
      { params: { path: { profile_id: profileId }, header: { 'Idempotency-Key': key } } },
      { ...config, body: undefined }
    ),
};
