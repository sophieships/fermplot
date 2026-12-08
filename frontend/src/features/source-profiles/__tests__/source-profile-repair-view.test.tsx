import { QueryClientProvider } from '@tanstack/react-query';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import {
  previewOf,
  STAGED_ID,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  answerProfileCommands,
  NEXT_REVISION_ID,
  PREVIEW_DIGEST,
  PROFILE_ID,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import { APIError, NetworkError } from '@/lib/api/errors';
import { SourceProfileRepairView } from '../source-profile-repair-view';

const api = vi.hoisted(() => ({ stage: vi.fn(), preview: vi.fn() }));
const profiles = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  revision: vi.fn(),
  propose: vi.fn(),
  approve: vi.fn(),
  listPinnedSources: vi.fn(),
}));
const apply = vi.hoisted(() => vi.fn());
const units = vi.hoisted(() => vi.fn());
const metric = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/endpoints/source-files', () => ({ sourceFilesAPI: api }));
vi.mock('@/lib/api/endpoints/source-profiles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/endpoints/source-profiles')>()),
  sourceProfilesAPI: profiles,
}));
vi.mock('@/lib/api/endpoints/data-sources', () => ({
  dataSourcesAPI: { applyChannelRules: apply },
}));
vi.mock('@/lib/api/endpoints/units', () => ({ unitsAPI: { list: units } }));
vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { get: metric } }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: 'technician' } },
  }),
}));

const LAYOUT = { target: 'timeseries', header: { find: ['Time (h)', 'OD 600'] } };
const ZONE = 'America/New_York';
const METRIC = {
  id: '99999999-9999-4999-8999-999999999991',
  name: 'Optical density',
  code: 'od_600',
};
const AU = unitFixture({
  id: '99999999-9999-4999-8999-999999999992',
  symbol: 'AU',
  name: 'Absorbance unit',
  unit_type: 'signal',
  base_unit_id: null,
});
const RULE = { action: 'metric', metric_id: METRIC.id, unit_id: AU.id } as const;
const RUN = '99999999-9999-4999-8999-999999999993';
const FIRST = '99999999-9999-4999-8999-999999999994';
const SECOND = '99999999-9999-4999-8999-999999999995';
const EXAMPLE = new File(['Time (h),OD 600\n0,0.1\n1,0.2\n'], 'example.csv', { type: 'text/csv' });
const reading = { row: 2, time_hours: 0, ts_utc: null, value_raw: '0.1', value: 0.1 };
const STALE_REVISION = {
  ...sourceProfile().revisions[0],
  state: 'approved',
  example_timezone: ZONE,
  pinned_source_count: 2,
  stale_rules: [{ channel: 'OD 600', metric_id: METRIC.id, unit_id: AU.id, stale: ['metric'] }],
};

beforeEach(() => {
  vi.clearAllMocks();
  answerProfileCommands(profiles, LAYOUT);
  const profile = sourceProfile();
  profiles.get.mockResolvedValue({
    ...profile,
    latest_approved_revision_id: REVISION_ID,
    revisions: [STALE_REVISION],
  });
  profiles.revision.mockResolvedValue({
    ...STALE_REVISION,
    profile_id: PROFILE_ID,
    layout: LAYOUT,
    sample_order: null,
    channels: {
      'OD 600': { ...RULE, metric_fingerprint: 'a'.repeat(64), unit_fingerprint: 'b'.repeat(64) },
    },
  });
  api.stage.mockResolvedValue(stagedReceipt());
  api.preview.mockResolvedValue(
    previewOf({
      series: [
        {
          channel: 'OD 600',
          column_position: 1,
          unit_symbol: null,
          record_count: 2,
          first: reading,
          last: { ...reading, row: 3, time_hours: 1, value: 0.2, value_raw: '0.2' },
          binding: {
            metric: METRIC,
            unit: AU,
            method: 'profile',
            confidence: 1,
            unit_resolution: 'resolved',
            candidates: null,
          },
          withheld: null,
          ignore_reason: null,
        },
      ],
    })
  );
  units.mockResolvedValue([AU]);
  metric.mockResolvedValue(metricFixture(METRIC.code, METRIC.name, { default_unit_id: AU.id }));
  profiles.listPinnedSources.mockResolvedValue({
    data_sources: [
      { id: FIRST, run_id: RUN, filename: 'reader.csv', run_name: 'Run 1' },
      { id: SECOND, run_id: RUN, filename: 'repeat.csv', run_name: 'Run 1' },
    ],
    total: 2,
    limit: 100,
    offset: 0,
  });
  apply.mockImplementation(async (id: string) => ({
    data_source_id: id,
    id: `job-${id}`,
    run_id: RUN,
    status: 'pending',
    created_at: '2026-11-15T10:00:00Z',
    completed_at: null,
    current_step: null,
  }));
});

function renderRepair() {
  return renderAt(
    `/data-library/source-profiles/${PROFILE_ID}/repair?revision=${REVISION_ID}`,
    <QueryClientProvider client={createTestQueryClient()}>
      <SourceProfileRepairView profileId={PROFILE_ID} revisionId={REVISION_ID} />
    </QueryClientProvider>
  );
}

async function openReview() {
  const user = userEvent.setup();
  await renderRepair();
  await user.upload(await screen.findByLabelText('Example file'), EXAMPLE);
  return user;
}

async function approve() {
  const user = await openReview();
  const button = await screen.findByRole('button', { name: 'Approve' });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  await screen.findByRole('button', { name: 'Reprocess 2 sources' });
  return user;
}

it('opens the stale channel with its old metric and unit under the recorded layout and zone', async () => {
  await openReview();

  expect(screen.getByRole('heading', { name: 'Review rules, revision 1' })).toBeVisible();
  expect(await screen.findByRole('button', { name: 'Metric for OD 600' })).toHaveTextContent(
    'Optical density'
  );
  await waitFor(() =>
    expect(screen.getByLabelText('Unit for OD 600')).toHaveTextContent('AU (Absorbance unit)')
  );
  expect(api.preview).toHaveBeenCalledWith(
    STAGED_ID,
    {
      layout_profile: LAYOUT,
      timezone: ZONE,
      channels: { 'OD 600': RULE },
    },
    expect.anything()
  );
});

it('proposes and approves a new revision before listing the sources pinned to the stale revision', async () => {
  await approve();

  expect(profiles.propose).toHaveBeenCalledWith(
    PROFILE_ID,
    {
      source_file_id: STAGED_ID,
      layout: LAYOUT,
      timezone: ZONE,
      channels: { 'OD 600': RULE },
    },
    `"source_profile:${PROFILE_ID}:1"`,
    expect.any(String)
  );
  expect(profiles.approve).toHaveBeenCalledWith(
    PROFILE_ID,
    NEXT_REVISION_ID,
    {
      preview_digest: PREVIEW_DIGEST,
      source_file_id: STAGED_ID,
    },
    expect.any(String)
  );
  expect(profiles.listPinnedSources).toHaveBeenCalledAfter(profiles.approve);
  expect(profiles.listPinnedSources).toHaveBeenCalledWith(
    PROFILE_ID,
    REVISION_ID,
    { limit: 100, offset: 0 },
    expect.anything()
  );
  expect(screen.getByRole('heading', { name: 'Sources' })).toBeVisible();
  expect(screen.getByText('reader.csv')).toBeVisible();
  expect(screen.getByText('repeat.csv')).toBeVisible();
});

it('resumes at Sources with a newer approved revision and lets the technician review again', async () => {
  const newer = { ...STALE_REVISION, id: NEXT_REVISION_ID, revision_number: 2, stale_rules: [] };
  const otherLayout = { ...newer, id: '99999999-9999-4999-8999-999999999996', revision_number: 3 };
  profiles.get.mockResolvedValue({
    ...sourceProfile(),
    latest_approved_revision_id: otherLayout.id,
    revisions: [otherLayout, newer, STALE_REVISION],
  });
  profiles.revision.mockImplementation(async (_profileId, id) => ({
    ...(id === otherLayout.id ? otherLayout : id === newer.id ? newer : STALE_REVISION),
    layout: id === otherLayout.id ? { ...LAYOUT, header: { find: ['Time (h)', 'pH'] } } : LAYOUT,
    profile_id: PROFILE_ID,
    channels: { 'OD 600': RULE },
    sample_order: null,
  }));

  const user = userEvent.setup();
  await renderRepair();
  const reprocess = await screen.findByRole('button', { name: 'Reprocess 2 sources' });
  const reviewAgain = screen.getByRole('button', { name: 'Review again' });
  expect(screen.queryByLabelText('Example file')).not.toBeInTheDocument();
  await user.click(reprocess);
  await waitFor(() => expect(screen.getAllByText('Queued')).toHaveLength(2));
  expect(apply.mock.calls.map(([, revision]) => revision)).toEqual([
    NEXT_REVISION_ID,
    NEXT_REVISION_ID,
  ]);
  await waitFor(() => expect(reviewAgain).toBeEnabled());
  await user.click(reviewAgain);
  expect(await screen.findByLabelText('Example file')).toBeVisible();
  expect(profiles.propose).not.toHaveBeenCalled();
  expect(profiles.approve).not.toHaveBeenCalled();
});

it('shows an active-job refusal and continues queuing the other source', async () => {
  apply.mockRejectedValueOnce(
    new APIError(409, 'Conflict', { detail: { code: 'ingestion_already_active' } })
  );
  const user = await approve();
  await user.click(screen.getByRole('button', { name: 'Reprocess 2 sources' }));

  const first = within(screen.getByRole('row', { name: /reader.csv/ }));
  const second = within(screen.getByRole('row', { name: /repeat.csv/ }));
  expect(
    await first.findByText('This data source already has ingestion work in progress.')
  ).toBeVisible();
  expect(await second.findByText('Queued')).toBeVisible();
  expect(apply.mock.calls.map(([id, revision]) => [id, revision])).toEqual([
    [FIRST, NEXT_REVISION_ID],
    [SECOND, NEXT_REVISION_ID],
  ]);
});

it('retries a lost response with that source’s key after the other source queues', async () => {
  apply.mockRejectedValueOnce(new NetworkError('Connection closed'));
  const user = await approve();
  await user.click(screen.getByRole('button', { name: 'Reprocess 2 sources' }));

  expect(await screen.findByText(/result could not be confirmed/i)).toBeVisible();
  await user.click(await screen.findByRole('button', { name: 'Reprocess 1 source' }));
  await waitFor(() => expect(screen.getAllByText('Queued')).toHaveLength(2));
  const keys = apply.mock.calls.map(([, , key]) => key);
  expect(keys[0]).toEqual(expect.any(String));
  expect(keys[1]).not.toBe(keys[0]);
  expect(keys[2]).toBe(keys[0]);
  expect(apply.mock.calls.map(([id]) => id)).toEqual([FIRST, SECOND, FIRST]);
});
