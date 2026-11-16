import type { LayoutFields } from '@/lib/validation/source-files.schema';
import {
  type ChannelRules,
  type SourceProfile,
  type SourceProfilePage,
  SourceProfilePageSchema,
  type SourceProfileReceipt,
  SourceProfileReceiptSchema,
  type SourceProfileRevision,
  SourceProfileRevisionSchema,
  SourceProfileSchema,
} from '@/lib/validation/source-profiles.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

/** A layout and channel rules proposed on a staged example file, previewed in its zone. */
export interface SourceProfileProposal {
  source_file_id: string;
  timezone: string | null;
  layout: LayoutFields;
  channels: ChannelRules;
}

function profilePath(profileId: string, ...rest: string[]): string {
  return ['/source-profiles', ...[profileId, ...rest].map(encodeURIComponent)].join('/');
}

function command(config: RequestConfig, headers: Record<string, string>): RequestConfig {
  return {
    ...config,
    headers: { ...(config.headers as Record<string, string> | undefined), ...headers },
    schema: SourceProfileReceiptSchema,
  };
}

export function sourceProfileEtag(profile: Pick<SourceProfile, 'id' | 'record_revision'>): string {
  return `"source_profile:${profile.id}:${profile.record_revision}"`;
}

export const sourceProfilesAPI = {
  list: (params: { limit: number; cursor?: string }, config: RequestConfig = {}) =>
    apiClient.get<SourceProfilePage>('/source-profiles', {
      ...config,
      params,
      cache: 'no-store',
      schema: SourceProfilePageSchema,
    }),

  get: (profileId: string, config: RequestConfig = {}) =>
    apiClient.get<SourceProfile>(profilePath(profileId), {
      ...config,
      cache: 'no-store',
      schema: SourceProfileSchema,
    }),

  revision: (profileId: string, revisionId: string, config: RequestConfig = {}) =>
    apiClient.get<SourceProfileRevision>(profilePath(profileId, 'revisions', revisionId), {
      ...config,
      schema: SourceProfileRevisionSchema,
    }),

  create: (
    body: SourceProfileProposal & { name: string },
    key: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<SourceProfileReceipt>(
      '/source-profiles',
      body,
      command(config, { 'Idempotency-Key': key })
    ),

  propose: (
    profileId: string,
    body: SourceProfileProposal,
    etag: string,
    key: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<SourceProfileReceipt>(
      profilePath(profileId, 'revisions'),
      body,
      command(config, { 'Idempotency-Key': key, 'If-Match': etag })
    ),

  approve: (
    profileId: string,
    revisionId: string,
    body: { preview_digest: string; source_file_id: string },
    key: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<SourceProfileReceipt>(
      profilePath(profileId, 'revisions', revisionId, 'approve'),
      body,
      command(config, { 'Idempotency-Key': key })
    ),

  retire: (profileId: string, key: string, config: RequestConfig = {}) =>
    apiClient.post<SourceProfileReceipt>(
      profilePath(profileId, 'retire'),
      undefined,
      command(config, { 'Idempotency-Key': key })
    ),
};
