import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { ValidationError } from '../../errors';
import type { RequestConfig } from '../../types';
import { dataSourcesAPI, type RunDataSourceListResponse } from '../data-sources';
import { type PreviewSeries, sourceFilesAPI } from '../source-files';
import { type SourceProfilePage, sourceProfilesAPI } from '../source-profiles';
import { previewAccounting, previewOf, STAGED_ID } from './source-file-fixtures';
import { PROFILE_ID, REVISION_ID, sourceProfile } from './source-profile-fixtures';

const mockFetch = vi.fn<typeof fetch>();

beforeEach(() => {
  mockFetch.mockReset();
  vi.stubGlobal('fetch', mockFetch);
});
afterEach(() => vi.unstubAllGlobals());

const UTC = '2026-11-01T13:00:00Z';
const NO_OFFSET = '2026-11-01T13:00:00';
const first = { row: 2, value: 7, value_raw: '7', ts_utc: UTC, time_hours: 0 };
const series: PreviewSeries = {
  channel: 'pH',
  column_position: 1,
  unit_symbol: null,
  record_count: 1,
  first,
  last: first,
  binding: null,
  ignore_reason: null,
  withheld: null,
};
const preview = previewOf({
  series: [series],
  accounting: previewAccounting({
    unread_row_numbers: [5, 8],
    unread_sample: [
      { row: 5, cells: ['bad'] },
      { row: 8, cells: ['bad'] },
    ],
  }),
});
const profile = sourceProfile();
const profilePage: SourceProfilePage = { schema_version: 1, items: [profile], next_cursor: null };
const revision = {
  ...profile.revisions[0],
  profile_id: PROFILE_ID,
  layout: {},
  channels: {},
};
const alignment = { kind: 'run_zero', actor_name: 'Ada', declared_at: UTC } as const;
const sources: RunDataSourceListResponse = {
  run_id: 'run-1',
  data_sources: [
    {
      id: 'source-1',
      source_type: 'csv_upload',
      source_kind: 'timeseries',
      source_name: null,
      filename: 'run.csv',
      created_at: UTC,
      origin_provenance: 'relative_frame',
      clock_alignment: alignment,
      source_profile: null,
      channel_rules_revision_id: null,
      rules_stale: false,
    },
  ],
  total: 1,
  limit: 25,
  offset: 0,
};

const readPreview = (config?: RequestConfig) =>
  sourceFilesAPI.preview(STAGED_ID, { layout_profile: {}, channels: {}, timezone: null }, config);

it.each([
  {
    field: 'first reading offset',
    read: readPreview,
    good: preview,
    bad: {
      ...preview,
      series: [{ ...series, first: { ...first, ts_utc: NO_OFFSET } }],
    },
    path: ['series', 0, 'first', 'ts_utc'],
  },
  {
    field: 'last reading offset',
    read: readPreview,
    good: preview,
    bad: {
      ...preview,
      series: [{ ...series, last: { ...first, ts_utc: NO_OFFSET } }],
    },
    path: ['series', 0, 'last', 'ts_utc'],
  },
  {
    field: 'unread sample order',
    read: readPreview,
    good: preview,
    bad: {
      ...preview,
      accounting: previewAccounting({
        unread_sample: [
          { row: 5, cells: ['bad'] },
          { row: 5, cells: ['bad'] },
        ],
      }),
    },
    path: ['accounting', 'unread_sample'],
  },
  {
    field: 'profile list creation offset',
    read: (config?: RequestConfig) => sourceProfilesAPI.list({ limit: 10 }, config),
    good: profilePage,
    bad: { ...profilePage, items: [{ ...profile, created_at: NO_OFFSET }] },
    path: ['items', 0, 'created_at'],
  },
  {
    field: 'profile detail creation offset',
    read: (config?: RequestConfig) => sourceProfilesAPI.get(PROFILE_ID, config),
    good: profile,
    bad: { ...profile, created_at: NO_OFFSET },
    path: ['created_at'],
  },
  {
    field: 'revision proposal offset in a profile',
    read: (config?: RequestConfig) => sourceProfilesAPI.get(PROFILE_ID, config),
    good: profile,
    bad: { ...profile, revisions: [{ ...profile.revisions[0], proposed_at: NO_OFFSET }] },
    path: ['revisions', 0, 'proposed_at'],
  },
  {
    field: 'revision decision offset',
    read: (config?: RequestConfig) => sourceProfilesAPI.revision(PROFILE_ID, REVISION_ID, config),
    good: revision,
    bad: { ...revision, decided_at: NO_OFFSET },
    path: ['decided_at'],
  },
  {
    field: 'clock-alignment declaration offset',
    read: (config?: RequestConfig) =>
      dataSourcesAPI.listForRun('run-1', { limit: 25, offset: 0 }, config),
    good: sources,
    bad: {
      ...sources,
      data_sources: [
        { ...sources.data_sources[0], clock_alignment: { ...alignment, declared_at: NO_OFFSET } },
      ],
    },
    path: ['data_sources', 0, 'clock_alignment', 'declared_at'],
  },
])(
  'rejects an invalid $field with a field path and retries on request',
  async ({ read, good, bad, path }) => {
    mockFetch.mockResolvedValueOnce(jsonResponse(bad));
    const result = read();
    await expect(result).rejects.toBeInstanceOf(ValidationError);
    await expect(result).rejects.toMatchObject({
      errors: { issues: [expect.objectContaining({ path })] },
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);
    mockFetch.mockClear();

    mockFetch.mockResolvedValueOnce(jsonResponse(bad)).mockResolvedValueOnce(jsonResponse(good));
    await expect(
      read({
        retry: {
          times: 2,
          delay: 0,
          shouldRetry: (error, attempt) => error instanceof ValidationError && attempt < 2,
        },
      })
    ).resolves.toBeDefined();

    expect(mockFetch).toHaveBeenCalledTimes(2);
  }
);
