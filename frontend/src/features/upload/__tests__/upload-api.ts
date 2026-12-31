import { act } from '@testing-library/react';
import { expect, vi } from 'vitest';
import { type ApiFetchStub, type RecordedRequest, stubApiFetch } from '@/__tests__/fetch-stub';
import {
  inspectionOf,
  previewOf,
  STAGED_ID,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  NEXT_REVISION_ID,
  PROFILE_ID,
  profileReceipt,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceFileInspection } from '@/lib/api/endpoints/source-files';
import type { UploadLimits } from '@/lib/api/endpoints/upload';
import type { components } from '@/lib/api/generated/openapi';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import type { ChannelRules } from '@/lib/validation/source-profiles.schema';
import { plainUploadAccepted } from './upload-fixtures';

export const TIMEZONE = '/api/settings/timezone/default';
export const LIMITS = '/api/upload/limits';
export const FILE_KIND = '/api/upload/file-kind';
export const UPLOAD = '/api/upload';
export const JOB = '/api/ingestions/{job_id}';
export const RETRY_JOB = '/api/ingestions/{job_id}/retry';
export const STAGE = '/api/source-files';
export const SOURCE_FILE = '/api/source-files/{source_file_id}';
export const COUNT = '/api/source-files/count';
export const INSPECTION = '/api/source-files/{source_file_id}/inspection';
export const SPECIFIED_SCHEMA = '/api/source-files/{source_file_id}/specified-schema';
export const STATION_CHANNELS = '/api/source-files/{source_file_id}/ambr-channels';
export const READER_KEYS = '/api/source-files/{source_file_id}/assay-reader-keys';
export const PREVIEW = '/api/source-files/{source_file_id}/preview';
export const SERIES = '/api/source-files/{source_file_id}/series';
export const SPLIT = '/api/source-files/{source_file_id}/split';
export const READ_SPLIT = '/api/source-file-splits/{split_id}';
export const PROFILES = '/api/source-profiles';
export const PROFILE = '/api/source-profiles/{profile_id}';
export const REVISIONS = '/api/source-profiles/{profile_id}/revisions';
export const REVISION = '/api/source-profiles/{profile_id}/revisions/{revision_id}';
export const APPROVE = '/api/source-profiles/{profile_id}/revisions/{revision_id}/approve';

const uploadLimits: UploadLimits = {
  accepted_extensions: ['.csv'],
  reactor_terms: ['r', 'br', 'run', 'vessel', 'bioreactor', 'fermenter', 'tank', 'ferm', 'unit'],
  specified_schema_extensions: ['.csv', '.xlsx'],
  accepted_media_types: ['text/csv'],
  assay_readers: [
    { reader: 'cedex_bio_ht', extensions: ['.txt'] },
    { reader: 'vi_cell_xr', extensions: ['.txt'] },
    { reader: 'nucleoview', extensions: ['.csv'] },
  ],
  layout_profile_extensions: ['.csv', '.tsv', '.txt', '.xlsx'],
  layout_profile_max_bytes: 1024,
  layout_profile_media_types: [],
  max_file_size_bytes: 50 * 1024 * 1024,
  station_extensions: ['.zip'],
};

export const stagedFile: components['schemas']['SourceFileDetailRead'] = {
  id: STAGED_ID,
  original_name: 'plate.csv',
  media_type: 'text/csv',
  size_bytes: 7,
  sha256: 'a'.repeat(64),
  layout_fingerprint: null,
  staged_by: 'Tech',
  created_at: '2026-11-15T10:00:00Z',
  expires_at: '2026-11-22T10:00:00Z',
  duplicate: null,
  ingested_source: null,
};

type Schemas = components['schemas'];
type Rule = Schemas['MetricRule-Output'] | Schemas['IgnoreRule'];

/** `inspection` as the server writes it: a metric rule states every field. */
export function inspectionReply(inspection: SourceFileInspection) {
  const written = (channels: ChannelRules): Record<string, Rule> =>
    Object.fromEntries(
      Object.entries(channels).map(([channel, rule]) => [
        channel,
        rule.action === 'metric'
          ? { unit_id: null, metric_fingerprint: null, unit_fingerprint: null, ...rule }
          : rule,
      ])
    );
  return {
    ...inspection,
    matches: inspection.matches.map((match) => ({
      ...match,
      next_revision: match.next_revision && {
        ...match.next_revision,
        channels: written(match.next_revision.channels),
      },
    })),
  };
}

/** Answers each source-profile command as committed on the fixture profile. */
export function serveProfileCommands(api: ApiFetchStub, layout: LayoutFields = {}) {
  api.on('post', PROFILES, profileReceipt('source_profiles.create', 'source_profile', PROFILE_ID));
  api.on('get', PROFILE, sourceProfile());
  api.on(
    'post',
    REVISIONS,
    profileReceipt('source_profiles.propose_revision', 'source_profile_revision', NEXT_REVISION_ID)
  );
  api.on(
    'post',
    APPROVE,
    profileReceipt('source_profiles.approve_revision', 'source_profile_revision', REVISION_ID)
  );
  api.on('get', REVISION, {
    ...sourceProfile().revisions[0],
    profile_id: PROFILE_ID,
    layout,
    channels: {},
    sample_order: null,
    example_source_file_id: null,
  });
}

/** The API of a workspace that reads a CSV as a UTC time series and accepts what is sent. */
export function stubUploadApi(): ApiFetchStub {
  const api = stubApiFetch();
  api.on('get', TIMEZONE, { timezone: 'UTC' });
  api.on('get', '/api/runs', { runs: [], total: 0, offset: 0, limit: 200 });
  api.on('get', INSPECTION, inspectionReply(inspectionOf()));
  api.on('get', LIMITS, uploadLimits);
  api.on('post', FILE_KIND, { file_kind: 'timeseries' });
  api.on('post', UPLOAD, plainUploadAccepted);
  api.on('post', STAGE, stagedReceipt());
  api.on('get', STAGE, { schema_version: 1, items: [], next_cursor: null });
  api.on('get', SOURCE_FILE, stagedFile);
  api.on('delete', SOURCE_FILE, {
    ...stagedReceipt(),
    operation: 'source_files.delete',
    status_code: 200,
  });
  api.on('post', PREVIEW, previewOf());
  api.on('get', '/api/units', []);
  api.on('get', '/api/metrics', { metrics: [], total: 0, limit: 100, offset: 0 });
  serveProfileCommands(api);
  return api;
}

/** The network drops the response, so the caller cannot know what the server did. */
export const dropConnection = () => Promise.reject(new TypeError('Failed to fetch'));

export const replayKey = (request: RecordedRequest) => request.headers.get('Idempotency-Key');

/** The multipart body of each upload sent, in order. */
export const uploads = (api: ApiFetchStub) =>
  api.requestsTo('post', UPLOAD).map((request) => request.body as FormData);

/** The `File` each staging request carried, in order. */
export const stagedFiles = (api: ApiFetchStub) =>
  api.requestsTo('post', STAGE).map(({ body }) => (body as FormData).get('file'));

/** Compares by identity: equality of two `File`s ignores their contents. */
export function expectStaged(api: ApiFetchStub, files: readonly File[]) {
  const sent = stagedFiles(api);
  expect(sent).toHaveLength(files.length);
  for (const [index, file] of files.entries()) expect(sent[index]).toBe(file);
}

export interface LayoutBody {
  layout_profile: LayoutFields;
  channels: ChannelRules;
  timezone: string | null;
}

/** The body of each preview asked for, in order. */
export const previewed = (api: ApiFetchStub) =>
  api.requestsTo('post', PREVIEW).map((request) => request.body as LayoutBody);

interface ProfileBody {
  name?: string;
  source_file_id: string;
  sample_order?: string | null;
  timezone: string | null;
  layout: LayoutFields;
  channels: ChannelRules;
}

/** The body of each profile created, in order. */
export const createdProfiles = (api: ApiFetchStub) =>
  api.requestsTo('post', PROFILES).map((request) => request.body as ProfileBody);

/** The body of each revision proposed, in order. */
export const proposedRevisions = (api: ApiFetchStub) =>
  api.requestsTo('post', REVISIONS).map((request) => request.body as ProfileBody);

/** The file and table each inspection asked for, in order. */
export const inspectedTables = (api: ApiFetchStub) =>
  api.requestsTo('get', INSPECTION).map(({ pathParams, query }) => ({
    source_file_id: pathParams.source_file_id,
    ...Object.fromEntries(query),
  }));

/** Lets every answered request reach the page, moving no fake clock. */
export async function settle(): Promise<void> {
  await act(async () => {
    for (let turn = 0; turn < 5; turn += 1) {
      if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(0);
      else await new Promise((resolve) => setTimeout(resolve, 0));
    }
  });
}
