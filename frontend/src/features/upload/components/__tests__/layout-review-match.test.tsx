import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  inspectionOf,
  previewOf,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  answerProfileCommands,
  NEXT_REVISION_ID,
  PREVIEW_DIGEST,
  PROFILE_ID,
  profileMatch,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceProfileMatch } from '@/lib/api/endpoints/source-files';
import { APIError, NetworkError } from '@/lib/api/errors';
import type { components } from '@/lib/api/generated/openapi';
import { LayoutReview } from '../layout-review';

const api = vi.hoisted(() => ({ stage: vi.fn(), inspect: vi.fn(), preview: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: api }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
const profiles = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  propose: vi.fn(),
  approve: vi.fn(),
  revision: vi.fn(),
}));
vi.mock('@/lib/api/endpoints/source-profiles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/endpoints/source-profiles')>()),
  sourceProfilesAPI: profiles,
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

const STAGED = '11111111-1111-4111-8111-111111111111';
const OTHER_PROFILE = '12121212-1212-4121-8121-121212121212';
const OTHER_REVISION = '99999999-9999-4999-8999-999999999999';
const LAYOUT = { target: 'timeseries', header: { find: ['Timestamp', 'pH', 'DO'] } };
const PH_RULE: components['schemas']['MetricRule-Input'] = {
  action: 'metric',
  metric_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  unit_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
};

const inspection = inspectionOf({
  sample: [{ row: 1, cells: ['Timestamp', 'pH', 'DO'] }],
  proposal: { evidence: {}, fields: { 'header.find': ['Timestamp', 'pH', 'DO'] }, questions: [] },
  channels: [],
  refusal: null,
});

function series(channel: string, column: number, first: string, last: string) {
  return {
    channel,
    column_position: column,
    unit_symbol: null,
    record_count: 2,
    first: {
      row: 2,
      time_hours: 0,
      ts_utc: '2026-11-01T13:00:00Z',
      value_raw: first,
      value: Number(first),
    },
    last: {
      row: 3,
      time_hours: 1,
      ts_utc: '2026-11-01T14:00:00Z',
      value_raw: last,
      value: Number(last),
    },
    binding: null,
    withheld: null,
    ignore_reason: null,
  };
}

const readings = previewOf({
  preview_digest: PREVIEW_DIGEST,
  series: [series('pH', 1, '7.01', '7.05'), series('DO', 2, '41.5', '40.2')],
  accounting: null,
  refusal: null,
});

const onUpload = vi.fn();

const file = new File(['Timestamp,pH,DO'], 'export.csv');
let client = createTestQueryClient();

function review(blockedReason: string | null) {
  return (
    <QueryClientProvider client={client}>
      <LayoutReview
        file={file}
        timezone="UTC"
        busy={false}
        blockedReason={blockedReason}
        onUpload={onUpload}
      />
    </QueryClientProvider>
  );
}

function openReview(matches: SourceProfileMatch[]) {
  api.inspect.mockResolvedValue({ ...inspection, matches });
  client = createTestQueryClient();
  const view = render(review(null));
  fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
  return view;
}

beforeEach(() => {
  vi.clearAllMocks();
  api.stage.mockResolvedValue(stagedReceipt(STAGED));
  api.preview.mockResolvedValue(readings);
  answerProfileCommands(profiles, { target: 'samples' });
});

it('uploads under the one profile revision a file matches exactly, without a review', async () => {
  const match = profileMatch('exact');
  openReview([match]);

  expect(await screen.findByRole('heading', { name: 'Matching profile' })).toBeVisible();
  expect(screen.getByText('Bioreactor export, revision 1')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));

  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, match.profile.revision.id, 'assay')
  );
  expect(profiles.revision).toHaveBeenCalledWith(PROFILE_ID, match.profile.revision.id);
  expect(api.preview).not.toHaveBeenCalled();
  expect(profiles.approve).not.toHaveBeenCalled();
});

it('leaves the choice between two exact matches to the person', async () => {
  openReview([
    profileMatch('exact'),
    profileMatch('exact', {
      profileId: OTHER_PROFILE,
      name: 'Old export',
      revisionId: OTHER_REVISION,
    }),
  ]);

  const choices = within(await screen.findByRole('group', { name: 'Profile' }));
  for (const radio of choices.getAllByRole('radio')) expect(radio).not.toBeChecked();
  const upload = screen.getByRole('button', { name: 'Upload' });
  expect(upload).toHaveAccessibleDescription('Choose a profile.');

  fireEvent.click(choices.getByRole('radio', { name: 'Old export, revision 1' }));
  fireEvent.click(upload);

  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, OTHER_REVISION, 'assay'));
  expect(profiles.revision).toHaveBeenCalledWith(OTHER_PROFILE, OTHER_REVISION);
});

it('names the sheet each matching profile reads of a workbook', async () => {
  openReview([
    profileMatch('exact', { sheet: 'pH 4 (1)' }),
    profileMatch('exact', {
      profileId: OTHER_PROFILE,
      name: 'Old export',
      revisionId: OTHER_REVISION,
      sheet: 'pH 4 (2)',
    }),
  ]);

  const choices = within(await screen.findByRole('group', { name: 'Profile' }));
  fireEvent.click(choices.getByRole('radio', { name: 'Old export, revision 1, sheet pH 4 (2)' }));
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));

  expect(choices.getByText('Bioreactor export, revision 1, sheet pH 4 (1)')).toBeVisible();
  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, OTHER_REVISION, 'assay'));
});

it('holds a matched upload while the destination blocks it', async () => {
  const { rerender } = openReview([profileMatch('exact')]);
  await screen.findByRole('heading', { name: 'Matching profile' });

  rerender(review('Review a planned unit upload elsewhere.'));

  const upload = screen.getByRole('button', { name: 'Upload' });
  expect(upload).toBeDisabled();
  expect(upload).toHaveAccessibleDescription('Review a planned unit upload elsewhere.');
});

it('reviews only the new headers of a partial match and extends its profile', async () => {
  openReview([
    profileMatch('partial', { added: ['DO'], layout: LAYOUT, channels: { pH: PH_RULE } }),
  ]);

  expect(
    await screen.findByRole('heading', { name: 'New columns for Bioreactor export' })
  ).toBeVisible();
  const shown = within(await screen.findByRole('region', { name: 'Readings' }));
  expect(await shown.findByText('41.5')).toBeVisible();
  expect(shown.queryByText('7.01')).not.toBeInTheDocument();
  expect(screen.queryByRole('combobox', { name: 'Reading of pH' })).not.toBeInTheDocument();
  expect(screen.getByRole('combobox', { name: 'Reading of DO' })).toBeVisible();
  expect(api.preview.mock.calls[0][1]).toEqual({
    layout_profile: LAYOUT,
    channels: { pH: PH_RULE },
    timezone: 'UTC',
  });

  const approve = screen.getByRole('button', { name: 'Approve' });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);

  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(profiles.create).not.toHaveBeenCalled();
  expect(profiles.propose).toHaveBeenCalledWith(
    PROFILE_ID,
    { source_file_id: STAGED, timezone: 'UTC', layout: LAYOUT, channels: { pH: PH_RULE } },
    `"source_profile:${PROFILE_ID}:1"`,
    expect.any(String)
  );
  expect(profiles.approve).toHaveBeenCalledWith(
    PROFILE_ID,
    NEXT_REVISION_ID,
    { preview_digest: PREVIEW_DIGEST, source_file_id: STAGED },
    expect.any(String)
  );
});

it('resends a proposal whose response was lost with the ETag it was first sent with', async () => {
  profiles.propose.mockRejectedValueOnce(new NetworkError('connection lost'));
  profiles.get.mockImplementation(async () => ({
    ...sourceProfile(),
    record_revision: profiles.propose.mock.calls.length > 0 ? 2 : 1,
  }));
  openReview([
    profileMatch('partial', { added: ['DO'], layout: LAYOUT, channels: { pH: PH_RULE } }),
  ]);
  const approve = await screen.findByRole('button', { name: 'Approve' });
  await waitFor(() => expect(approve).toBeEnabled());

  fireEvent.click(approve);
  expect(await screen.findByRole('alert')).toBeVisible();
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);

  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  const [lost, retried] = profiles.propose.mock.calls;
  expect(retried.slice(2)).toEqual([`"source_profile:${PROFILE_ID}:1"`, lost[3]]);
  expect(lost[2]).toBe(retried[2]);
});

it('offers several partial matches and extends the one picked', async () => {
  openReview([
    profileMatch('partial', { added: ['DO'], layout: LAYOUT }),
    profileMatch('partial', {
      profileId: OTHER_PROFILE,
      name: 'Old export',
      added: ['pH', 'DO'],
      layout: LAYOUT,
    }),
  ]);

  const choices = within(await screen.findByRole('group', { name: 'Profile' }));
  fireEvent.click(choices.getByRole('radio', { name: /^Old export, revision 1/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Review new columns' }));

  expect(await screen.findByRole('heading', { name: 'New columns for Old export' })).toBeVisible();
  expect(await screen.findByRole('combobox', { name: 'Reading of pH' })).toBeVisible();
});

it('reviews a matched file as a new profile on request', async () => {
  openReview([profileMatch('exact')]);

  fireEvent.click(await screen.findByRole('button', { name: 'New profile' }));

  expect(await screen.findByRole('heading', { name: 'Review the layout' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Profile name' })).toHaveValue('export');
});

it('names a profile name already taken and uploads nothing', async () => {
  profiles.create.mockRejectedValueOnce(
    new APIError(409, 'Conflict', { detail: { code: 'source_profile_name_taken' } })
  );
  openReview([]);
  const approve = await screen.findByRole('button', { name: 'Approve' });
  await waitFor(() => expect(approve).toBeEnabled());

  fireEvent.click(approve);

  expect(
    await screen.findByText('A profile with this name exists. Choose another name.')
  ).toBeVisible();
  expect(onUpload).not.toHaveBeenCalled();
  expect(profiles.approve).not.toHaveBeenCalled();

  fireEvent.change(screen.getByRole('textbox', { name: 'Profile name' }), {
    target: { value: 'export 2' },
  });
  fireEvent.click(approve);
  await waitFor(() => expect(onUpload).toHaveBeenCalled());
  expect(profiles.create.mock.calls[1][0].name).toBe('export 2');
});

it('approves the first revision of the profile it created when reading it back failed', async () => {
  profiles.get.mockRejectedValueOnce(new NetworkError('connection lost'));
  openReview([]);
  const approve = await screen.findByRole('button', { name: 'Approve' });
  await waitFor(() => expect(approve).toBeEnabled());

  fireEvent.click(approve);
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Profile name' })).toBeDisabled();
  fireEvent.click(approve);

  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, REVISION_ID, 'timeseries'));
  expect(profiles.create).toHaveBeenCalledTimes(1);
  expect(profiles.propose).not.toHaveBeenCalled();
});

it('opens layout review when the backend supplies an unrecognized match kind', async () => {
  const match = profileMatch('exact');
  Reflect.set(match, 'kind', 'similar');

  openReview([match]);

  expect(await screen.findByRole('heading', { name: 'Review the layout' })).toBeVisible();
  expect(screen.queryByRole('button', { name: /^Upload$/ })).toBeNull();
});
