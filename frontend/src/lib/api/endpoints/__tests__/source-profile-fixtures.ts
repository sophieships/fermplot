import type { Mock } from 'vitest';
import type { SourceProfileMatch } from '@/lib/api/endpoints/source-files';
import type {
  SourceProfile,
  SourceProfileReceipt,
  SourceProfileRevision,
} from '@/lib/api/endpoints/source-profiles';
import type { LayoutFields } from '@/lib/validation/source-files.schema';

export const PROFILE_ID = '44444444-4444-4444-8444-444444444444';
export const REVISION_ID = '55555555-5555-4555-8555-555555555555';
export const NEXT_REVISION_ID = '66666666-6666-4666-8666-666666666666';
export const PREVIEW_DIGEST = 'd'.repeat(64);

const MOMENT = '2026-11-15T10:00:00Z';

export function profileReceipt(
  operation: SourceProfileReceipt['operation'],
  kind: SourceProfileReceipt['result']['kind'],
  id: string
): SourceProfileReceipt {
  return {
    receipt_id: '77777777-7777-4777-8777-777777777777',
    operation,
    idempotency_key: `${operation}-key`,
    status_code: 201,
    committed_at: MOMENT,
    result: { kind, id, record_revision: '1' },
  };
}

export function sourceProfile(name = 'Bioreactor export'): SourceProfile {
  return {
    id: PROFILE_ID,
    name,
    record_revision: 1,
    created_by: 'Tech',
    created_at: MOMENT,
    retired_at: null,
    latest_approved_revision_id: null,
    revisions: [
      {
        id: REVISION_ID,
        revision_number: 1,
        state: 'proposed',
        example_timezone: 'UTC',
        proposed_by: 'Tech',
        proposed_at: MOMENT,
        decided_by: null,
        decided_at: null,
        source_count: 0,
        pinned_source_count: 0,
        stale_rules: [],
        body_digest: 'a'.repeat(64),
        example_sha256: 'b'.repeat(64),
        preview_digest: PREVIEW_DIGEST,
        approved_preview_digest: null,
      },
    ],
  };
}

/** A match on the fixture profile; a partial one extends it by the `added` headers. */
export function profileMatch(
  kind: SourceProfileMatch['kind'],
  {
    profileId = PROFILE_ID,
    name = 'Bioreactor export',
    revisionId = REVISION_ID,
    sheet = null,
    added = [],
    layout = {},
    channels = {},
  }: {
    profileId?: string;
    name?: string;
    revisionId?: string;
    sheet?: string | null;
    added?: string[];
    layout?: LayoutFields;
    channels?: NonNullable<SourceProfileMatch['next_revision']>['channels'];
  } = {}
): SourceProfileMatch {
  return {
    kind,
    profile: { id: profileId, name, revision: { id: revisionId, revision_number: 1 } },
    sheet,
    known: ['Timestamp'],
    new: added,
    absent: [],
    next_revision:
      kind === 'partial'
        ? {
            source_file_id: '11111111-1111-4111-8111-111111111111',
            timezone: 'UTC',
            layout,
            channels,
            sample_order: null,
          }
        : null,
  };
}

type ProfilesDouble = Record<'create' | 'get' | 'propose' | 'approve' | 'revision', Mock>;

/** Answers each source-profile command as committed on the fixture profile. */
export function answerProfileCommands(api: ProfilesDouble, layout: LayoutFields = {}) {
  api.create.mockResolvedValue(
    profileReceipt('source_profiles.create', 'source_profile', PROFILE_ID)
  );
  api.get.mockResolvedValue(sourceProfile());
  api.propose.mockResolvedValue(
    profileReceipt('source_profiles.propose_revision', 'source_profile_revision', NEXT_REVISION_ID)
  );
  api.approve.mockResolvedValue(
    profileReceipt('source_profiles.approve_revision', 'source_profile_revision', REVISION_ID)
  );
  api.revision.mockResolvedValue({
    ...sourceProfile().revisions[0],
    profile_id: PROFILE_ID,
    layout,
    channels: {},
    sample_order: null,
    example_source_file_id: null,
  } satisfies SourceProfileRevision);
}
