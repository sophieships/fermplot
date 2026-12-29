import { type RecordedRequest, stubApiFetch } from '@/__tests__/fetch-stub';
import { stagedReceipt } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  NEXT_REVISION_ID,
  PROFILE_ID,
  profileReceipt,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';

export const routes = {
  profile: '/api/source-profiles/{profile_id}',
  propose: '/api/source-profiles/{profile_id}/revisions',
  revision: '/api/source-profiles/{profile_id}/revisions/{revision_id}',
  approve: '/api/source-profiles/{profile_id}/revisions/{revision_id}/approve',
  reject: '/api/source-profiles/{profile_id}/revisions/{revision_id}/reject',
  pinned: '/api/source-profiles/{profile_id}/revisions/{revision_id}/sources',
  stage: '/api/source-files',
  inspection: '/api/source-files/{source_file_id}/inspection',
  preview: '/api/source-files/{source_file_id}/preview',
  series: '/api/source-files/{source_file_id}/series',
} as const;

export const key = (request: RecordedRequest) => request.headers.get('Idempotency-Key');

/** Serves the fixture profile, and answers each command on it as committed. */
export function stubProfileApi() {
  const api = stubApiFetch();
  api.on('get', routes.profile, sourceProfile());
  api.on(
    'post',
    routes.propose,
    profileReceipt('source_profiles.propose_revision', 'source_profile_revision', NEXT_REVISION_ID)
  );
  api.on('post', routes.approve, ({ pathParams }) =>
    profileReceipt(
      'source_profiles.approve_revision',
      'source_profile_revision',
      pathParams.revision_id
    )
  );
  api.on(
    'post',
    routes.reject,
    profileReceipt('source_profiles.reject_revision', 'source_profile_revision', REVISION_ID)
  );
  api.on('post', routes.stage, stagedReceipt());
  return api;
}

export const PROFILE_URL = `/data-library/source-profiles/${PROFILE_ID}`;
