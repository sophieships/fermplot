import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';
import { inTurn, refusal } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import {
  inspectionOf,
  previewAccounting,
  previewOf,
  STAGED_ID,
  seriesListing,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  NEXT_REVISION_ID,
  PROFILE_ID,
  profileReceipt,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceProfile } from '@/lib/api/endpoints/source-profiles';
import type { components } from '@/lib/api/generated/openapi';
import SourceProfileView from '../source-profile-view';
import { key, PROFILE_URL, routes, stubProfileApi } from './profile-api-stub';

let api: ReturnType<typeof stubProfileApi>;

const profile = sourceProfile();
const revision: components['schemas']['SourceProfileRevisionRead'] &
  SourceProfile['revisions'][number] = {
  ...profile.revisions[0],
  example_source_file_id: STAGED_ID,
  profile_id: PROFILE_ID,
  sample_order: null,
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
const inspectionBody = (patch: Parameters<typeof inspectionOf>[0]) => ({
  ...inspectionOf(patch),
  proposal: null,
  matches: [],
});
const inspection = inspectionBody({
  sha256: preview.sha256,
  sample: [
    { row: 1, cells: ['Time', 'Mass'] },
    { row: 2, cells: ['h', 'kg'] },
  ],
});

beforeEach(() => {
  api = stubProfileApi();
  api.on('get', '/api/units', []);
  api.on('get', routes.revision, revision);
  api.on('get', routes.inspection, inspection);
  api.on('post', routes.preview, preview);
});

/** Serves the profile with `pending` proposed after an approved first revision. */
function serveSecondProposal(pending: typeof revision) {
  const approved: typeof revision = { ...revision, state: 'approved' };
  api.on('get', routes.profile, {
    ...profile,
    revisions: [pending, approved],
    latest_approved_revision_id: REVISION_ID,
  });
  api.on('get', routes.revision, ({ pathParams }) =>
    pathParams.revision_id === REVISION_ID ? approved : pending
  );
}

const second = { id: NEXT_REVISION_ID, sha256: 'f'.repeat(64) };

/** Stages the second export as `second`, which previews as `changes` to the example's preview. */
function serveSecondExport(changes: Partial<typeof preview>, example = preview) {
  api.on('post', routes.stage, stagedReceipt(second.id));
  api.on('get', routes.inspection, ({ pathParams }) =>
    pathParams.source_file_id === STAGED_ID ? inspection : { ...inspection, ...second }
  );
  api.on('post', routes.preview, ({ pathParams }) =>
    pathParams.source_file_id === STAGED_ID ? example : { ...preview, ...second, ...changes }
  );
}

const review = (id = REVISION_ID, role: 'technician' | 'viewer' = 'technician') =>
  renderApp(<SourceProfileView profileId={PROFILE_ID} revisionId={id} />, {
    url: `${PROFILE_URL}?revision=${id}`,
    auth: { role },
  });

const uploadSecond = (name: string) =>
  userEvent.upload(screen.getByLabelText(/Check a second export/), new File(['second'], name));

it('replays the first revision decision on its displayed digest after checking a changed unit', async () => {
  serveSecondExport({
    preview_digest: 'e'.repeat(64),
    series: [{ ...series, unit_symbol: 'g' }],
  });
  api.on(
    'post',
    routes.approve,
    inTurn(
      () => Promise.reject(new TypeError('Connection lost')),
      profileReceipt('source_profiles.approve_revision', 'source_profile_revision', REVISION_ID)
    )
  );
  await review();
  expect(await screen.findByText('Calibration')).toBeVisible();
  expect(screen.getByText('Unread rows · 24')).toBeVisible();
  await uploadSecond('later.csv');
  expect(await screen.findByText('Mass · kg → g')).toBeVisible();
  const checked = api.lastRequest('post', routes.preview);
  expect(checked.pathParams).toEqual({ source_file_id: second.id });
  expect(checked.body).toEqual({
    layout_profile: revision.layout,
    channels: revision.channels,
    timezone: 'UTC',
  });
  await userEvent.click(screen.getByRole('button', { name: 'Approve revision 1' }));
  await userEvent.click(await screen.findByRole('button', { name: 'Retry decision' }));
  await screen.findByText('Revision 1 approved.');
  const approvals = api.requestsTo('post', routes.approve);
  expect(approvals).toHaveLength(2);
  const [lost, replayed] = approvals;
  for (const { pathParams, body } of [lost, replayed]) {
    expect(pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: REVISION_ID });
    expect(body).toEqual({ source_file_id: STAGED_ID, preview_digest: 'c'.repeat(64) });
  }
  expect(key(replayed)).toBe(key(lost));
  expect(key(lost)).toBeTruthy();
  expect(api.requestsTo('post', /source-profiles(\/[^/]+\/revisions)?$/)).toEqual([]);
});

it('matches a longer export while showing its additional skipped rows', async () => {
  const accounting = previewAccounting({
    ...preview.accounting,
    total_rows: 52,
    rows_read: 32,
    rows_excluded: 16,
    rows_unread: 2,
    unread_row_numbers: [24, 48],
  });
  serveSecondExport({ accounting });
  await review();
  await screen.findByLabelText(/Check a second export/);
  await uploadSecond('second.csv');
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
  serveSecondProposal(pending);
  api.on('post', routes.preview, {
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
  expect(api.requestsTo('post', routes.reject)).toEqual([]);
  await userEvent.click(within(confirmation).getByRole('button', { name: 'Reject revision' }));
  await waitFor(() => expect(api.requestsTo('post', routes.reject)).toHaveLength(1));
  const rejected = api.lastRequest('post', routes.reject);
  expect(rejected.pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: NEXT_REVISION_ID });
  expect(key(rejected)).toBeTruthy();
  expect(api.requestsTo('post', routes.propose)).toEqual([]);
});

it('requires the same example bytes after expiry and refreshes a changed digest', async () => {
  api.on('get', routes.revision, { ...revision, example_source_file_id: null });
  api.on('post', routes.stage, inTurn(stagedReceipt('wrong'), stagedReceipt()));
  api.on('post', routes.preview, ({ pathParams }) =>
    pathParams.source_file_id === 'wrong' ? previewOf({ id: 'wrong' }) : preview
  );
  api.on('get', routes.inspection, ({ pathParams }) =>
    pathParams.source_file_id === 'wrong' ? inspectionBody({ id: 'wrong' }) : inspection
  );
  api.on('post', routes.approve, refusal(409, { code: 'preview_digest_mismatch' }));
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
  api.on('post', routes.preview, { ...preview, preview_digest: '9'.repeat(64) });
  await userEvent.click(screen.getByRole('button', { name: 'Preview again' }));
  await waitFor(() => expect(approve).toBeEnabled());
  await userEvent.click(approve);
  await waitFor(() => expect(api.requestsTo('post', routes.approve)).toHaveLength(2));
  const approved = api.lastRequest('post', routes.approve);
  expect(approved.pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: REVISION_ID });
  expect(approved.body).toEqual({ source_file_id: STAGED_ID, preview_digest: '9'.repeat(64) });
  expect(key(approved)).toBeTruthy();
});

it('keeps review controls off a viewer’s direct link', async () => {
  await review(REVISION_ID, 'viewer');
  await screen.findByRole('cell', { name: 'Proposed' });
  expect(screen.queryByRole('button', { name: /Approve|Reject/ })).toBeNull();
  expect(api.requestsTo('post', routes.preview)).toEqual([]);
});

it('requests a smaller example for a new proposal when the preview exceeds its bound', async () => {
  api.on(
    'post',
    routes.preview,
    refusal(413, {
      code: 'preview_bound_exceeded',
      message: 'Too many records',
      bound: 'records',
      limit: 300000,
      found: 300001,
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
  serveSecondProposal(pending);
  serveSecondExport(
    { series: [] },
    {
      ...preview,
      accounting: previewAccounting({
        block_sample: [
          { row: 1, cells: ['Rinse'], scope: 'unread', marker: 'Rinse' },
          { row: 8, cells: ['Time', 'Mass'], scope: 'selected', marker: 'V1' },
        ],
        header_row: 8,
      }),
    }
  );
  api.on('post', routes.series, ({ pathParams }) =>
    pathParams.source_file_id === STAGED_ID
      ? { ...seriesListing(['V1']), sha256: preview.sha256 }
      : { ...seriesListing(['V1', 'V2']), ...second }
  );
  await review(NEXT_REVISION_ID);
  expect(await screen.findByText('Unread block · Rinse')).toBeVisible();
  await uploadSecond('two.csv');
  expect(await screen.findByText('Extra vessel · V2')).toBeVisible();
  expect(screen.getByText('Missing channel · Mass')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Approve revision 2' }));
  await waitFor(() => expect(api.requestsTo('post', routes.approve)).toHaveLength(1));
  const approved = api.lastRequest('post', routes.approve);
  expect(approved.pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: NEXT_REVISION_ID });
  expect(approved.body).toEqual({ source_file_id: STAGED_ID, preview_digest: 'c'.repeat(64) });
  expect(key(approved)).toBeTruthy();
});
