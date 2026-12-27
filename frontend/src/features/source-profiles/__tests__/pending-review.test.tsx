import { QueryClientProvider } from '@tanstack/react-query';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  inspectionOf,
  previewAccounting,
  previewOf,
  STAGED_ID,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  answerProfileCommands,
  NEXT_REVISION_ID,
  PROFILE_ID,
  profileReceipt,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import { APIError } from '@/lib/api/errors';
import SourceProfileView from '../source-profile-view';

const api = vi.hoisted(() => ({
  stage: vi.fn(),
  inspect: vi.fn(),
  preview: vi.fn(),
  series: vi.fn(),
}));
const profiles = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  revision: vi.fn(),
  propose: vi.fn(),
  approve: vi.fn(),
  reject: vi.fn(),
}));
const auth = vi.hoisted(() => ({ role: 'technician' }));
vi.mock('@/lib/api/endpoints/source-files', () => ({ sourceFilesAPI: api }));
vi.mock('@/lib/api/endpoints/source-profiles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/endpoints/source-profiles')>()),
  sourceProfilesAPI: profiles,
}));
vi.mock('@/lib/api/endpoints/units', () => ({ unitsAPI: { list: async () => [] } }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'reviewer:workspace',
    principal: { active_workspace: { role: auth.role } },
  }),
}));

const profile = sourceProfile();
const revision = {
  ...profile.revisions[0],
  example_source_file_id: STAGED_ID,
  profile_id: PROFILE_ID,
  channels: { Alarm: { action: 'ignore', reason: 'not_wanted' } },
  layout: { target: 'timeseries', header: { find: ['Time', 'Mass'] }, units: 'row_below_header' },
};
const reading = { row: 3, time_hours: 0, ts_utc: null, value: 1, value_raw: '1' };
const series = {
  channel: 'Mass',
  unit_symbol: 'kg',
  record_count: 1,
  first: reading,
  last: reading,
  binding: null,
  withheld: null,
  ignore_reason: null,
  column_position: 1,
};
const preview = previewOf({
  sha256: revision.example_sha256,
  preview_digest: 'c'.repeat(64),
  series: [series],
  accounting: previewAccounting({
    units_row: 2,
    rows_unread: 1,
    unread_row_numbers: [24],
    unread_sample: [{ row: 24, cells: ['Calibration', '8'] }],
  }),
});
const inspection = inspectionOf({
  sha256: preview.sha256,
  sample: [
    { row: 1, cells: ['Time', 'Mass'] },
    { row: 2, cells: ['h', 'kg'] },
  ],
});

beforeEach(() => {
  vi.resetAllMocks();
  auth.role = 'technician';
  answerProfileCommands(profiles);
  profiles.revision.mockResolvedValue(revision);
  profiles.reject.mockResolvedValue(
    profileReceipt('source_profiles.reject_revision', 'source_profile_revision', REVISION_ID)
  );
  api.inspect.mockResolvedValue(inspection);
  api.preview.mockResolvedValue(preview);
});

async function review(id = REVISION_ID) {
  await renderAt(
    `/data-library/source-profiles/${PROFILE_ID}?revision=${id}`,
    <QueryClientProvider client={createTestQueryClient()}>
      <SourceProfileView profileId={PROFILE_ID} revisionId={id} />
    </QueryClientProvider>
  );
}

it('replays the first revision decision on its displayed digest after checking a changed unit', async () => {
  const second = { id: NEXT_REVISION_ID, sha256: 'f'.repeat(64) };
  api.stage.mockResolvedValue(stagedReceipt(second.id));
  api.preview.mockImplementation(async (id) =>
    id === STAGED_ID
      ? preview
      : {
          ...preview,
          ...second,
          preview_digest: 'e'.repeat(64),
          series: [{ ...series, unit_symbol: 'g' }],
        }
  );
  api.inspect.mockImplementation(async (id) =>
    id === STAGED_ID ? inspection : { ...inspection, ...second }
  );
  profiles.approve.mockRejectedValueOnce(new Error('Connection lost'));
  await review();
  expect(await screen.findByText('Calibration')).toBeVisible();
  expect(screen.getByText('Unread rows · 24')).toBeVisible();
  await userEvent.upload(
    screen.getByLabelText(/Check a second export/),
    new File(['different'], 'later.csv')
  );
  expect(await screen.findByText('Mass · kg → g')).toBeVisible();
  expect(api.preview).toHaveBeenLastCalledWith(
    second.id,
    { layout_profile: revision.layout, channels: revision.channels, timezone: 'UTC' },
    expect.anything()
  );
  await userEvent.click(screen.getByRole('button', { name: 'Approve revision 1' }));
  await userEvent.click(await screen.findByRole('button', { name: 'Retry decision' }));
  await screen.findByText('Revision 1 approved.');
  const key = profiles.approve.mock.calls[0][3];
  expect(profiles.approve).toHaveBeenCalledTimes(2);
  expect(profiles.approve).toHaveBeenLastCalledWith(
    PROFILE_ID,
    REVISION_ID,
    { source_file_id: STAGED_ID, preview_digest: 'c'.repeat(64) },
    key
  );
  expect(profiles.create).not.toHaveBeenCalled();
  expect(profiles.propose).not.toHaveBeenCalled();
});

it('matches a longer export while showing its additional skipped rows', async () => {
  const second = { id: NEXT_REVISION_ID, sha256: 'f'.repeat(64) };
  const accounting = previewAccounting({
    ...preview.accounting,
    total_rows: 52,
    rows_read: 32,
    rows_excluded: 16,
    rows_unread: 2,
    unread_row_numbers: [24, 48],
  });
  api.stage.mockResolvedValue(stagedReceipt(second.id));
  api.inspect.mockImplementation(async (id) =>
    id === STAGED_ID ? inspection : { ...inspection, ...second }
  );
  api.preview.mockImplementation(async (id) =>
    id === STAGED_ID ? preview : { ...preview, ...second, accounting }
  );
  await review();
  await userEvent.upload(
    await screen.findByLabelText(/Check a second export/),
    new File(['same layout'], 'second.csv')
  );
  expect(await screen.findByText('Second export matches the example layout')).toBeVisible();
  expect(screen.getByText(/32 rows read, 16 excluded, 2 unread/)).toBeVisible();
});

it('compares a subsequent proposal with the approved revision and allows rejection of a refused preview', async () => {
  const pending = {
    ...revision,
    id: NEXT_REVISION_ID,
    revision_number: 2,
    example_timezone: 'Europe/Berlin',
  };
  const approved = { ...revision, state: 'approved' };
  profiles.get.mockResolvedValue({
    ...profile,
    revisions: [pending, approved],
    latest_approved_revision_id: REVISION_ID,
  });
  profiles.revision.mockImplementation(async (_, id) => (id === REVISION_ID ? approved : pending));
  api.preview.mockResolvedValue({
    ...preview,
    refusal: { code: 'layout_unit_conflict', message: 'Unit conflict', context: {} },
  });
  await review(NEXT_REVISION_ID);
  await screen.findByText('Unit conflict');
  const row = screen.getByText('Time zone').closest('tr')!;
  expect(within(row).getByText('Europe/Berlin')).toBeVisible();
  expect(within(row).getByText('UTC')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Approve revision 2' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: 'Reject revision' }));
  const confirmation = await screen.findByRole('alertdialog', { name: 'Reject revision 2?' });
  expect(profiles.reject).not.toHaveBeenCalled();
  await userEvent.click(within(confirmation).getByRole('button', { name: 'Reject revision' }));
  expect(profiles.reject).toHaveBeenCalledWith(PROFILE_ID, NEXT_REVISION_ID, expect.any(String));
  expect(profiles.propose).not.toHaveBeenCalled();
});

it('requires the same example bytes after expiry and refreshes a changed digest', async () => {
  profiles.revision.mockResolvedValue({ ...revision, example_source_file_id: null });
  api.stage.mockResolvedValueOnce(stagedReceipt('wrong')).mockResolvedValue(stagedReceipt());
  api.preview.mockResolvedValueOnce(previewOf({ id: 'wrong' }));
  api.inspect.mockResolvedValueOnce(inspectionOf({ id: 'wrong' }));
  profiles.approve.mockRejectedValueOnce(
    new APIError(409, 'Conflict', { detail: { code: 'preview_digest_mismatch' } })
  );
  await review();
  const input = await screen.findByLabelText('Restage example');
  await userEvent.upload(input, new File(['wrong'], 'file.csv'));
  await screen.findByText(/These bytes do not match/);
  const approve = screen.getByRole('button', { name: 'Approve revision 1' });
  expect(approve).toBeDisabled();
  await userEvent.upload(input, new File(['original'], 'renamed.csv'));
  await screen.findByText('Calibration');
  await userEvent.click(approve);
  await screen.findByText(/The preview changed/);
  expect(approve).toBeDisabled();
  api.preview.mockResolvedValue({ ...preview, preview_digest: '9'.repeat(64) });
  await userEvent.click(screen.getByRole('button', { name: 'Preview again' }));
  await waitFor(() => expect(approve).toBeEnabled());
  await userEvent.click(approve);
  expect(profiles.approve).toHaveBeenLastCalledWith(
    PROFILE_ID,
    REVISION_ID,
    { source_file_id: STAGED_ID, preview_digest: '9'.repeat(64) },
    expect.any(String)
  );
});

it('keeps review controls off a viewer’s direct link', async () => {
  auth.role = 'viewer';
  await review();
  await screen.findByRole('cell', { name: 'Proposed' });
  expect(screen.queryByRole('button', { name: /Approve|Reject/ })).toBeNull();
  expect(api.preview).not.toHaveBeenCalled();
});

it('requests a smaller example for a new proposal when the preview exceeds its bound', async () => {
  api.preview.mockRejectedValue(
    new APIError(413, 'Too large', {
      detail: {
        code: 'preview_bound_exceeded',
        message: 'Too many records',
        bound: 'records',
        limit: 300000,
        found: 300001,
      },
    })
  );
  await review();
  expect(await screen.findByText('Too many records')).toBeVisible();
  expect(screen.getByText(/request a smaller example/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Approve revision 1' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Reject revision' })).toBeEnabled();
});

it('shows unread blocks and extra vessels on a second export before approving the selected revision', async () => {
  const pending = {
    ...revision,
    id: NEXT_REVISION_ID,
    revision_number: 2,
    layout: {
      ...revision.layout,
      blocks: { read: [{ marker: 'V1' }], unread: ['Rinse'] },
      series: { select: 'V1' },
    },
  };
  const approved = { ...revision, state: 'approved' };
  profiles.get.mockResolvedValue({
    ...profile,
    revisions: [pending, approved],
    latest_approved_revision_id: REVISION_ID,
  });
  profiles.revision.mockImplementation(async (_, id) => (id === REVISION_ID ? approved : pending));
  const second = { id: 'second', sha256: 'f'.repeat(64) };
  api.stage.mockResolvedValue(stagedReceipt(second.id));
  api.inspect.mockImplementation(async (id) =>
    id === STAGED_ID ? inspection : { ...inspection, ...second }
  );
  api.preview.mockImplementation(async (id) =>
    id === STAGED_ID
      ? {
          ...preview,
          accounting: previewAccounting({
            block_sample: [
              { row: 1, cells: ['Rinse'], scope: 'unread', marker: 'Rinse' },
              { row: 8, cells: ['Time', 'Mass'], scope: 'selected', marker: 'V1' },
            ],
            header_row: 8,
          }),
        }
      : { ...preview, ...second, series: [] }
  );
  api.series.mockImplementation(async (id) =>
    id === STAGED_ID
      ? { id, sha256: preview.sha256, series: [{ label: 'V1', row_count: 2 }] }
      : {
          ...second,
          series: [
            { label: 'V1', row_count: 2 },
            { label: 'V2', row_count: 4 },
          ],
        }
  );
  await review(NEXT_REVISION_ID);
  expect(await screen.findByText('Unread block · Rinse')).toBeVisible();
  await userEvent.upload(
    screen.getByLabelText(/Check a second export/),
    new File(['vessels'], 'two.csv')
  );
  expect(await screen.findByText('Extra vessel · V2')).toBeVisible();
  expect(screen.getByText('Missing channel · Mass')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Approve revision 2' }));
  expect(profiles.approve).toHaveBeenCalledWith(
    PROFILE_ID,
    NEXT_REVISION_ID,
    { source_file_id: STAGED_ID, preview_digest: 'c'.repeat(64) },
    expect.any(String)
  );
});
