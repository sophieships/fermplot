import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  inspectionOf,
  previewAccounting,
  previewOf,
  stagedReceipt,
  workbookInspection,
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
import type { LayoutFields } from '@/lib/validation/source-files.schema';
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

function openReview(matches: SourceProfileMatch[], inspected = inspection) {
  api.inspect.mockResolvedValue({ ...inspected, matches });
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

it('uploads under the one profile revision a file matches exactly, after preview', async () => {
  const match = profileMatch('exact');
  openReview([match]);

  expect(await screen.findByRole('heading', { name: 'Matching profile' })).toBeVisible();
  expect(screen.getByText('Bioreactor export, revision 1')).toBeVisible();
  await screen.findByRole('region', { name: 'Readings' });
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));

  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, match.profile.revision.id, 'assay')
  );
  expect(profiles.revision).toHaveBeenCalledWith(
    PROFILE_ID,
    match.profile.revision.id,
    expect.objectContaining({ signal: expect.any(AbortSignal) })
  );
  expect(api.preview.mock.calls[0][1]).toEqual({
    layout_profile: { target: 'samples' },
    channels: {},
    timezone: 'UTC',
  });
  expect(profiles.approve).not.toHaveBeenCalled();
});

it('shows the preview limit and uploads an exact match using the loaded revision', async () => {
  api.preview.mockRejectedValueOnce(
    new APIError(413, 'Content Too Large', {
      detail: {
        code: 'preview_bound_exceeded',
        message: 'Too many readings.',
        bound: 'records',
        limit: 300000,
        found: 300001,
      },
    })
  );
  openReview([profileMatch('exact')]);

  expect(within(await screen.findByRole('alert')).getByText('300,001')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  expect(onUpload).toHaveBeenCalledWith(STAGED, REVISION_ID, 'assay');
});

const loggerLayout: LayoutFields = {
  target: 'timeseries',
  header: { find: ['Timestamp', 'pH', 'Timestamp', 'pH'] },
  columns: [
    { role: 'time' },
    { role: 'value', time_column: 0, series: 'A' },
    { role: 'time' },
    { role: 'value', time_column: 2, series: 'B' },
  ],
  series: { select: 'A' },
};

it.each(['B', 'LG-999'])('approves the selected logger beside %s', async (peer) => {
  api.preview
    .mockResolvedValueOnce(
      previewOf({
        accounting: previewAccounting({
          first_column: 1,
          preamble_sample: [
            { row: 1, column: 2, text: peer },
            { row: 1, column: 4, text: 'A' },
          ],
          selected_sample: [{ row: 4, column: 2, text: '7.2' }],
        }),
        preview_digest: 'e'.repeat(64),
      })
    )
    .mockResolvedValue(
      previewOf({
        accounting: previewAccounting({
          first_column: 1,
          selected_sample: [{ row: 4, column: 4, text: '6.2' }],
        }),
        preview_digest: PREVIEW_DIGEST,
      })
    );
  openReview([profileMatch('series_review', { layout: loggerLayout })]);
  expect(await screen.findByText(`R1C3 ${peer}`)).toBeVisible();
  expect(screen.queryByText('R4C3 7.2')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument();
  const approve = screen.getByRole('button', { name: 'Approve' });
  expect(approve).toBeDisabled();
  const first = screen.getByLabelText(/Column 3 · pH/);
  const second = screen.getByLabelText(/Column 5 · pH/);
  expect(first).toHaveValue('');
  expect(second).toHaveValue('');
  fireEvent.change(first, { target: { value: peer } });
  fireEvent.change(second, { target: { value: peer } });
  expect(approve).toBeDisabled();
  fireEvent.change(second, { target: { value: 'LG-123' } });
  expect(approve).toBeDisabled();
  fireEvent.change(second, { target: { value: 'A' } });
  expect(await screen.findByText('R4C5 6.2')).toBeVisible();
  fireEvent.click(approve);
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(profiles.propose.mock.calls[0][1].layout.columns).toEqual([
    { role: 'time' },
    { role: 'value', time_column: 0, series: peer },
    { role: 'time' },
    { role: 'value', time_column: 2, series: 'A' },
  ]);
  expect(profiles.approve.mock.calls[0][2].preview_digest).toBe(PREVIEW_DIGEST);
});

it('keeps a reviewable duplicate header available alongside an exact match', async () => {
  const layout: LayoutFields = {
    header: { find: ['Time (h)', 'pH', 'pH'] },
    columns: [
      { role: 'time' },
      { role: 'value', time_column: 0 },
      { role: 'unread', reason: 'other' },
    ],
  };
  openReview([
    profileMatch('exact', { profileId: OTHER_PROFILE, name: 'Another sheet' }),
    profileMatch('series_review', { layout }),
  ]);
  const choice = await screen.findByRole('radio', { name: 'Bioreactor export, revision 1' });
  expect(choice).not.toBeChecked();
  fireEvent.click(choice);
  fireEvent.click(screen.getByRole('button', { name: 'Review columns' }));
  const picker = await screen.findByRole('combobox', { name: 'pH' });
  const approve = screen.getByRole('button', { name: 'Approve' });
  expect(approve).toBeDisabled();
  fireEvent.change(picker, { target: { value: '2' } });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(profiles.propose.mock.calls[0][1].layout.columns).toEqual([
    { role: 'time' },
    { role: 'unread', reason: 'other' },
    { role: 'value', time_column: 0 },
  ]);
});

it('requires a fresh time column when moving a repeated value between clocks', async () => {
  const layout: LayoutFields = {
    header: { find: ['Time (h)', 'pH', 'Time (h)', 'pH'] },
    columns: [
      { role: 'time' },
      { role: 'value', time_column: 0 },
      { role: 'time' },
      { role: 'unread', reason: 'other' },
    ],
  };
  api.preview.mockResolvedValue({
    ...readings,
    accounting: previewAccounting({ first_column: 0 }),
  });
  openReview([profileMatch('series_review', { layout })]);
  const value = await screen.findByRole('combobox', { name: 'pH' });
  const approve = screen.getByRole('button', { name: 'Approve' });
  fireEvent.change(value, { target: { value: '1' } });
  const time = screen.getByRole('combobox', { name: 'Time column for pH' });
  fireEvent.change(time, { target: { value: '0' } });
  await waitFor(() => expect(approve).toBeEnabled());

  fireEvent.change(value, { target: { value: '3' } });
  expect(time).toHaveValue('');
  expect(approve).toBeDisabled();
  expect(screen.queryByRole('region', { name: 'Readings' })).not.toBeInTheDocument();
  fireEvent.change(time, { target: { value: '2' } });
  await waitFor(() => expect(approve).toBeEnabled());
  expect(time).toHaveDisplayValue('Column 3');
  const columns = [
    { role: 'time' },
    { role: 'unread', reason: 'other' },
    { role: 'time' },
    { role: 'value', time_column: 2 },
  ];
  expect(api.preview.mock.lastCall?.[1].layout_profile.columns).toEqual(columns);
  fireEvent.click(approve);
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(profiles.propose.mock.calls[0][1].layout.columns).toEqual(columns);
});

it('reviews repeated headers in the selected block without moving an identifier', async () => {
  const layout: LayoutFields = {
    header: { find: ['Time', 'Temp', 'Other', 'Vessel'] },
    series: { select: 'B' },
    blocks: {
      read: [
        { marker: 'A' },
        { marker: 'Logger B', series: 'B', header: ['Time', 'pH', 'pH', 'pH'] },
      ],
    },
    columns: [
      { role: 'time' },
      { role: 'value', time_column: 0 },
      { role: 'unread', reason: 'other' },
      { role: 'identifier' },
    ],
  };
  openReview([profileMatch('series_review', { layout })]);
  const picker = await screen.findByRole('combobox', { name: 'pH' });
  expect(
    within(picker)
      .getAllByRole('option')
      .map((option) => option.textContent)
  ).toEqual(['Choose a column', 'Table column 2', 'Table column 3']);
  const approve = screen.getByRole('button', { name: 'Approve' });
  expect(approve).toBeDisabled();
  fireEvent.change(picker, { target: { value: '2' } });
  await waitFor(() => expect(approve).toBeEnabled());
});

it('assigns each sample metric to a distinct repeated header and preserves the unread slot', async () => {
  const layout: LayoutFields = {
    target: 'samples',
    header: { find: ['Time', 'Sample', 'Gln', 'Gln', 'Gln'] },
    columns: [
      { role: 'time' },
      { role: 'sample_code' },
      { role: 'analyte', metric: 'gln-a', unit: 'mM' },
      { role: 'analyte', metric: 'gln-b', unit: 'g/L' },
      { role: 'unread', reason: 'other' },
    ],
  };
  const match = profileMatch('series_review', { layout });
  if (match.next_revision) match.next_revision.sample_order = 'reading_after_sample';
  openReview([match]);
  const first = await screen.findByRole('combobox', { name: 'Gln · gln-a' });
  const second = screen.getByRole('combobox', { name: 'Gln · gln-b' });
  const approve = screen.getByRole('button', { name: 'Approve' });
  fireEvent.change(first, { target: { value: '3' } });
  expect(approve).toBeDisabled();
  fireEvent.change(second, { target: { value: '3' } });
  expect(approve).toBeDisabled();
  expect(approve).toHaveAccessibleDescription('Choose a different column for each measurement.');
  fireEvent.change(second, { target: { value: '4' } });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);
  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'assay'));
  expect(profiles.propose.mock.calls[0][1].sample_order).toBe('reading_after_sample');
  expect(profiles.propose.mock.calls[0][1].layout.columns).toEqual([
    { role: 'time' },
    { role: 'sample_code' },
    { role: 'unread', reason: 'other' },
    { role: 'analyte', metric: 'gln-a', unit: 'mM' },
    { role: 'analyte', metric: 'gln-b', unit: 'g/L' },
  ]);
});

it('does not offer an upload when series review exceeds the preview limit', async () => {
  api.preview.mockRejectedValueOnce(
    new APIError(413, 'Content Too Large', {
      detail: {
        code: 'preview_bound_exceeded',
        message: 'Too many readings.',
        bound: 'records',
        limit: 300000,
        found: 300001,
      },
    })
  );
  openReview([profileMatch('series_review', { layout: loggerLayout })]);
  await screen.findByRole('alert');
  expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument();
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
  await waitFor(() => expect(upload).toBeEnabled());
  fireEvent.click(upload);

  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, OTHER_REVISION, 'assay'));
  expect(profiles.revision).toHaveBeenCalledWith(
    OTHER_PROFILE,
    OTHER_REVISION,
    expect.objectContaining({ signal: expect.any(AbortSignal) })
  );
});

const workbookLayout = { ...LAYOUT, container: { kind: 'workbook', sheet: 'Vessel 2' } };
const selected = previewOf({
  ...readings,
  accounting: previewAccounting({
    sheet: 'Vessel 2',
    preamble_sample: [{ row: 1, column: 1, text: '202' }],
    selected_sample: [{ row: 5, column: 3, text: '81' }],
  }),
});

it('previews the chosen exact revision before uploading from its sheet', async () => {
  answerProfileCommands(profiles, workbookLayout);
  api.preview.mockResolvedValue(selected);
  openReview(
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
  expect(api.preview.mock.calls[0][1].layout_profile).toEqual(workbookLayout);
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
  api.preview
    .mockResolvedValueOnce({
      ...readings,
      accounting: previewAccounting({ sheet: 'Vessel 1', header_row: 8 }),
    })
    .mockResolvedValue({
      ...selected,
      accounting: previewAccounting({
        ...selected.accounting,
        header_row: row,
        selected_sample: [{ row: row + 1, column: 3, text: '81' }],
      }),
      preview_digest: 'f'.repeat(64),
    });
  openReview([profileMatch('partial', { sheet: 'Original', layout: first })], book);
  await screen.findByRole('region', { name: 'Readings' });
  expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
  const sheets = within(screen.getByRole('group', { name: 'Sheet' }));
  expect(sheets.getByRole('radio', { name: /^Vessel 1/ })).not.toBeChecked();
  const alternate = sheets.getByRole('radio', { name: /^Vessel 2/ });
  if (row === 61) {
    api.inspect.mockResolvedValueOnce({
      ...book,
      container: null,
      header_row: null,
      proposal: null,
      matches: [],
    });
  }
  api.inspect.mockResolvedValueOnce({
    ...book,
    container: workbookLayout.container,
    header_row: row,
    proposal: { ...book.proposal, questions: [] },
    matches: [
      profileMatch('partial', { profileId: OTHER_PROFILE, name: 'Other', layout: first }),
      profileMatch('partial', { sheet: 'Original', layout: workbookLayout }),
    ],
  });
  fireEvent.click(alternate);
  if (row === 61) {
    const header = await screen.findByRole('spinbutton', { name: 'Header row' });
    expect(header).toHaveValue(null);
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
    fireEvent.change(header, { target: { value: '61' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() =>
      expect(api.inspect).toHaveBeenLastCalledWith(
        STAGED,
        { sheet: 'Vessel 2', headerRow: 61 },
        expect.anything()
      )
    );
  }
  expect(await screen.findByText('R1C2 202')).toBeVisible();
  expect(screen.getByText(row === 61 ? 'R62C4 81' : 'R2C4 81')).toBeVisible();
  expect(screen.getByText('7.01')).toBeVisible();
  expect(api.preview).toHaveBeenLastCalledWith(
    STAGED,
    expect.objectContaining({ layout_profile: workbookLayout }),
    expect.anything()
  );
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(profiles.propose.mock.calls[0][0]).toBe(PROFILE_ID);
  expect(profiles.propose.mock.calls[0][1].layout).toEqual(workbookLayout);
  expect(profiles.approve.mock.calls[0][2].preview_digest).toBe('f'.repeat(64));
});

it('holds a matched upload while the destination blocks it', async () => {
  const { rerender } = openReview([profileMatch('exact')]);
  await screen.findByRole('heading', { name: 'Matching profile' });

  rerender(review('Review a planned unit upload elsewhere.'));

  const upload = screen.getByRole('button', { name: 'Upload' });
  expect(upload).toBeDisabled();
  expect(upload).toHaveAccessibleDescription('Review a planned unit upload elsewhere.');
});

it('shows the file and approved time units before proposing a changed clock', async () => {
  const layout = {
    ...LAYOUT,
    columns: [{ role: 'time', time: { kind: 'elapsed', unit: 'min' } }],
  };
  openReview([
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
  expect(profiles.propose).not.toHaveBeenCalled();
  const approve = screen.getByRole('button', { name: 'Approve' });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(profiles.propose.mock.calls[0][1].layout.columns[0].time.unit).toBe('min');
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
