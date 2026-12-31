import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn, refusal } from '@/__tests__/fetch-stub';
import {
  previewAccounting,
  previewOf,
  workbookInspection,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  NEXT_REVISION_ID,
  PREVIEW_DIGEST,
  PROFILE_ID,
  profileMatch,
  profileReceipt,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceProfileMatch } from '@/lib/api/endpoints/source-files';
import {
  APPROVE,
  createdProfiles,
  dropConnection,
  INSPECTION,
  inspectedTables,
  inspectionReply,
  PREVIEW,
  PROFILE,
  PROFILES,
  previewed,
  proposedRevisions,
  REVISION,
  REVISIONS,
  replayKey,
  serveProfileCommands,
} from '../../__tests__/upload-api';
import {
  overBound,
  STAGED,
  semicolon,
  twoChannelInspection,
  twoChannels,
} from './layout-review-fixtures';
import {
  approveButton,
  onUpload,
  openReview,
  serveInspection,
  stubReviewApi,
} from './layout-review-harness';

const OTHER_PROFILE = '12121212-1212-4121-8121-121212121212';
const OTHER_REVISION = '99999999-9999-4999-8999-999999999999';
const creationReceipt = profileReceipt('source_profiles.create', 'source_profile', PROFILE_ID);
const proposalReceipt = profileReceipt(
  'source_profiles.propose_revision',
  'source_profile_revision',
  NEXT_REVISION_ID
);
const LAYOUT = { target: 'timeseries', header: { find: ['Timestamp', 'pH', 'DO'] } };
const PH_RULE = {
  action: 'metric' as const,
  metric_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  unit_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  metric_fingerprint: null,
  unit_fingerprint: null,
};

let api: ApiFetchStub;

function openMatched(matches: SourceProfileMatch[], inspection = twoChannelInspection) {
  serveInspection(api, { ...inspection, matches });
  return openReview();
}

beforeEach(() => {
  api = stubReviewApi();
  api.on('post', PREVIEW, twoChannels);
  serveProfileCommands(api, { target: 'samples' });
});

it('names the saved date order and shows both ends when this file is ambiguous', async () => {
  serveProfileCommands(api, {
    target: 'timeseries',
    columns: [{ role: 'time', time: { format: 'month_first' } }],
  });
  openMatched([profileMatch('exact')], semicolon);
  expect(
    await screen.findByText(
      /saved layout uses month first.*1 Nov 2026, 13:00 UTC.*1 Nov 2026, 14:00 UTC/
    )
  ).toBeVisible();
});

it('uploads under the one profile revision a file matches exactly, after preview', async () => {
  const match = profileMatch('exact');
  openMatched([match]);

  expect(await screen.findByRole('heading', { name: 'Matching profile' })).toBeVisible();
  expect(screen.getByText('Bioreactor export, revision 1')).toBeVisible();
  await screen.findByRole('region', { name: 'Readings' });
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));

  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, match.profile.revision.id, 'assay')
  );
  expect(api.lastRequest('get', REVISION).pathParams).toEqual({
    profile_id: PROFILE_ID,
    revision_id: match.profile.revision.id,
  });
  expect(previewed(api)[0]).toEqual({
    layout_profile: { target: 'samples' },
    channels: {},
    timezone: 'UTC',
  });
  expect(api.requestsTo('post', APPROVE)).toEqual([]);
});

it('names the series a matching profile will import before upload', async () => {
  serveProfileCommands(api, { ...LAYOUT, series: { select: 'Bench-02' } });
  openMatched([profileMatch('exact')]);

  expect(await screen.findByText('Selected series: Bench-02')).toBeVisible();
  expect(onUpload).not.toHaveBeenCalled();
});

it('shows the preview limit and uploads an exact match using the loaded revision', async () => {
  api.on('post', PREVIEW, inTurn(overBound, twoChannels));
  openMatched([profileMatch('exact')]);

  expect(within(await screen.findByRole('alert')).getByText('300,001')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  expect(onUpload).toHaveBeenCalledWith(STAGED, REVISION_ID, 'assay');
});

it('leaves the choice between two exact matches to the person', async () => {
  openMatched([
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
  await waitFor(() => expect(upload).toBeEnabled());
  fireEvent.click(upload);

  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, OTHER_REVISION, 'assay'));
  expect(api.lastRequest('get', REVISION).pathParams).toEqual({
    profile_id: OTHER_PROFILE,
    revision_id: OTHER_REVISION,
  });
});

const workbookLayout = { ...LAYOUT, container: { kind: 'workbook', sheet: 'Vessel 2' } };
const selected = previewOf({
  ...twoChannels,
  accounting: previewAccounting({
    sheet: 'Vessel 2',
    preamble_sample: [{ row: 1, column: 1, text: '202' }],
    selected_sample: [{ row: 5, column: 3, text: '81' }],
  }),
});

it('previews the chosen exact revision before uploading from its sheet', async () => {
  serveProfileCommands(api, workbookLayout);
  api.on('post', PREVIEW, selected);
  openMatched(
    [
      profileMatch('exact', { sheet: 'Vessel 1' }),
      profileMatch('exact', {
        profileId: OTHER_PROFILE,
        name: 'Old export',
        revisionId: OTHER_REVISION,
        sheet: 'Vessel 2',
      }),
    ],
    workbookInspection
  );

  const choices = within(await screen.findByRole('group', { name: 'Profile' }));
  fireEvent.click(choices.getByRole('radio', { name: 'Old export, revision 1, sheet Vessel 2' }));
  const upload = screen.getByRole('button', { name: 'Upload' });
  expect(upload).toBeDisabled();
  expect(await screen.findByText('R1C2 202')).toBeVisible();
  expect(screen.getByText('R5C4 81')).toBeVisible();
  expect(previewed(api)[0].layout_profile).toEqual(workbookLayout);
  fireEvent.click(upload);
  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, OTHER_REVISION, 'timeseries'));
});

it.each([1, 61])('approves the replacement sheet chosen at header row %i', async (row) => {
  const first = { ...LAYOUT, container: workbookInspection.container };
  const book = {
    ...workbookInspection,
    sheets: workbookInspection.sheets.map((sheet) =>
      sheet.name === 'Vessel 2' && row === 61 ? { ...sheet, rows: 65, tables: [] } : sheet
    ),
  };
  api.on(
    'post',
    PREVIEW,
    inTurn(
      {
        ...twoChannels,
        accounting: previewAccounting({ sheet: 'Vessel 1', header_row: 8 }),
      },
      {
        ...selected,
        accounting: previewAccounting({
          ...selected.accounting,
          header_row: row,
          selected_sample: [{ row: row + 1, column: 3, text: '81' }],
        }),
        preview_digest: 'f'.repeat(64),
      }
    )
  );
  openMatched([profileMatch('partial', { sheet: 'Original', layout: first })], book);
  await screen.findByRole('region', { name: 'Readings' });
  expect(approveButton()).toBeDisabled();
  const sheets = within(screen.getByRole('group', { name: 'Sheet' }));
  expect(sheets.getByRole('radio', { name: /^Vessel 1/ })).not.toBeChecked();
  const alternate = sheets.getByRole('radio', { name: /^Vessel 2/ });
  const chosen = inspectionReply({
    ...book,
    container: { kind: 'workbook', sheet: 'Vessel 2', header_rows: 1 },
    header_row: row,
    proposal: { ...book.proposal, questions: [] },
    matches: [
      profileMatch('partial', { profileId: OTHER_PROFILE, name: 'Other', layout: first }),
      profileMatch('partial', { sheet: 'Original', layout: workbookLayout }),
    ],
  });
  const noTable = { ...chosen, container: null, header_row: null, proposal: null, matches: [] };
  api.on('get', INSPECTION, row === 61 ? inTurn(noTable, chosen) : chosen);
  fireEvent.click(alternate);
  if (row === 61) {
    const header = await screen.findByRole('spinbutton', { name: 'Header row' });
    expect(header).toHaveValue(null);
    expect(approveButton()).toBeDisabled();
    fireEvent.change(header, { target: { value: '61' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() =>
      expect(inspectedTables(api).at(-1)).toEqual({
        source_file_id: STAGED,
        sheet: 'Vessel 2',
        header_row: '61',
      })
    );
  }
  expect(await screen.findByText('R1C2 202')).toBeVisible();
  expect(screen.getByText(row === 61 ? 'R62C4 81' : 'R2C4 81')).toBeVisible();
  expect(screen.getByText('7.01')).toBeVisible();
  expect(previewed(api).at(-1)?.layout_profile).toEqual(workbookLayout);
  fireEvent.click(approveButton());
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(api.lastRequest('post', REVISIONS).pathParams).toEqual({ profile_id: PROFILE_ID });
  expect(proposedRevisions(api)[0].layout).toEqual(workbookLayout);
  expect(api.lastRequest('post', APPROVE).body).toMatchObject({
    preview_digest: 'f'.repeat(64),
  });
});

it('holds a matched upload while the destination blocks it', async () => {
  const { block } = openMatched([profileMatch('exact')]);
  await screen.findByRole('heading', { name: 'Matching profile' });

  block('Review a planned unit upload elsewhere.');

  const upload = screen.getByRole('button', { name: 'Upload' });
  expect(upload).toBeDisabled();
  expect(upload).toHaveAccessibleDescription('Review a planned unit upload elsewhere.');
});

it('shows the file and approved time units before proposing a changed clock', async () => {
  const layout = {
    ...LAYOUT,
    columns: [{ role: 'time', time: { kind: 'elapsed', unit: 'min' } }],
  };
  openMatched([
    {
      ...profileMatch('partial', { layout }),
      time_unit_changes: [
        'Table column 1 (Elapsed) uses minutes. The approved profile uses hours.',
      ],
    },
  ]);
  expect(await screen.findByText(/uses minutes.*uses hours/)).toHaveTextContent(
    'Approve a new revision to use the file’s time unit.'
  );
  expect(proposedRevisions(api)).toEqual([]);
  const approve = approveButton();
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(proposedRevisions(api)[0].layout.columns).toEqual(layout.columns);
});

it('reviews only the new headers of a partial match and extends its profile', async () => {
  openMatched([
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
  expect(previewed(api)[0]).toEqual({
    layout_profile: LAYOUT,
    channels: { pH: PH_RULE },
    timezone: 'UTC',
  });

  const approve = approveButton();
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);

  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(createdProfiles(api)).toEqual([]);
  const proposal = api.lastRequest('post', REVISIONS);
  expect(proposal.pathParams).toEqual({ profile_id: PROFILE_ID });
  expect(proposal.body).toEqual({
    source_file_id: STAGED,
    timezone: 'UTC',
    layout: LAYOUT,
    channels: { pH: PH_RULE },
  });
  expect(proposal.headers.get('If-Match')).toBe(`"source_profile:${PROFILE_ID}:1"`);
  expect(replayKey(proposal)).toEqual(expect.any(String));
  const approval = api.lastRequest('post', APPROVE);
  expect(approval.pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: NEXT_REVISION_ID });
  expect(approval.body).toEqual({ preview_digest: PREVIEW_DIGEST, source_file_id: STAGED });
  expect(replayKey(approval)).toEqual(expect.any(String));
});

it('resends a proposal whose response was lost with the ETag it was first sent with', async () => {
  api.on('post', REVISIONS, inTurn(dropConnection, proposalReceipt));
  api.on('get', PROFILE, () => ({
    ...sourceProfile(),
    record_revision: proposedRevisions(api).length > 0 ? 2 : 1,
  }));
  openMatched([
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
  const [lost, retried] = api.requestsTo('post', REVISIONS);
  expect(lost.headers.get('If-Match')).toBe(`"source_profile:${PROFILE_ID}:1"`);
  expect(retried.headers.get('If-Match')).toBe(lost.headers.get('If-Match'));
  expect(replayKey(retried)).toBe(replayKey(lost));
});

it('offers several partial matches and extends the one picked', async () => {
  openMatched([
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
  openMatched([profileMatch('exact')], {
    ...twoChannelInspection,
    suggested_profile_name: 'export 3',
  });

  fireEvent.click(await screen.findByRole('button', { name: 'New profile' }));

  expect(await screen.findByRole('heading', { name: 'Review the layout' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Profile name' })).toHaveValue('export 3');
});

it('suggests the next free name after a concurrent creation and waits for approval', async () => {
  api.on(
    'post',
    PROFILES,
    inTurn(
      refusal(409, { code: 'source_profile_name_taken', suggested_name: 'export 2' }),
      creationReceipt
    )
  );
  openMatched([]);
  const approve = await screen.findByRole('button', { name: 'Approve' });
  await waitFor(() => expect(approve).toBeEnabled());

  fireEvent.click(approve);

  expect(
    await screen.findByText('That name was taken. Check the suggested name and approve again.')
  ).toBeVisible();
  expect(onUpload).not.toHaveBeenCalled();
  expect(api.requestsTo('post', APPROVE)).toEqual([]);

  expect(screen.getByRole('textbox', { name: 'Profile name' })).toHaveValue('export 2');
  fireEvent.click(approve);
  await waitFor(() => expect(onUpload).toHaveBeenCalled());
  expect(createdProfiles(api)[1].name).toBe('export 2');
});

it('approves the first revision of the profile it created when reading it back failed', async () => {
  api.on('get', PROFILE, inTurn(dropConnection, sourceProfile()));
  openMatched([]);
  const approve = await screen.findByRole('button', { name: 'Approve' });
  await waitFor(() => expect(approve).toBeEnabled());

  fireEvent.click(approve);
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Profile name' })).toBeDisabled();
  fireEvent.click(approve);

  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, REVISION_ID, 'timeseries'));
  expect(createdProfiles(api)).toHaveLength(1);
  expect(proposedRevisions(api)).toEqual([]);
});

it('opens layout review when the backend supplies an unrecognized match kind', async () => {
  const match = profileMatch('exact');
  Reflect.set(match, 'kind', 'similar');

  openMatched([match]);

  expect(await screen.findByRole('heading', { name: 'Review the layout' })).toBeVisible();
  expect(screen.queryByRole('button', { name: /^Upload$/ })).toBeNull();
});
