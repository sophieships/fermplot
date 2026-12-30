import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it } from 'vitest';
import { type ApiFetchStub } from '@/__tests__/fetch-stub';
import {
  previewAccounting,
  seriesListing,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  PREVIEW_DIGEST,
  PROFILE_ID,
  REVISION_ID,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceFileInspection } from '@/lib/api/endpoints/source-files';
import {
  APPROVE,
  createdProfiles,
  PREVIEW,
  PROFILES,
  previewed,
  replayKey,
  SERIES,
} from '../../__tests__/upload-api';
import {
  chooseDayFirst,
  DAY_FIRST,
  delimited,
  readings,
  STAGED,
  semicolon,
} from './layout-review-fixtures';
import {
  approveButton,
  onUpload,
  openReview,
  serveInspection,
  stubReviewApi,
} from './layout-review-harness';

let api: ApiFetchStub;

beforeEach(() => {
  api = stubReviewApi();
  serveInspection(api, semicolon);
});

function refused(context: Record<string, unknown>) {
  return {
    ...readings,
    series: [],
    accounting: null,
    refusal: { code: 'x', message: 'No.', context },
  };
}

it('saves the readings shown as an approved profile and uploads under it', async () => {
  openReview();
  await screen.findByRole('heading', { name: 'Review the layout' });
  const approve = approveButton();
  expect(approve).toHaveAccessibleDescription('Answer every question to read the file.');
  expect(screen.getByText('1 Nov 2026, 13:00:00 · 2 Nov 2026, 13:10:00')).toBeInTheDocument();
  expect(screen.getByText('11 Jan 2026, 13:00:00 · 11 Feb 2026, 13:10:00')).toBeInTheDocument();

  await chooseDayFirst();
  await waitFor(() => expect(approve).toBeEnabled());
  const shown = within(screen.getByRole('region', { name: 'Readings' }));
  expect(shown.getByText('7,05')).toBeVisible();
  expect(shown.getByText('1 Nov 2026, 13:00 UTC')).toBeVisible();
  fireEvent.click(approve);

  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, REVISION_ID, 'timeseries'));
  expect(api.lastRequest('post', PREVIEW).pathParams).toEqual({ source_file_id: STAGED });
  const [body] = previewed(api);
  expect(body.layout_profile.columns).toEqual([DAY_FIRST, { role: 'value', time_column: 0 }]);
  expect(createdProfiles(api)).toEqual([
    {
      name: 'export',
      source_file_id: STAGED,
      timezone: 'UTC',
      layout: body.layout_profile,
      channels: {},
    },
  ]);
  expect(replayKey(api.lastRequest('post', PROFILES))).toMatch(/./);
  const approval = api.lastRequest('post', APPROVE);
  expect(approval.pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: REVISION_ID });
  expect(approval.body).toEqual({ preview_digest: PREVIEW_DIGEST, source_file_id: STAGED });
  expect(replayKey(approval)).toEqual(expect.any(String));
  expect(screen.queryByRole('button', { name: 'Split into runs' })).not.toBeInTheDocument();
});

it('marks only the series run data would withhold, and still approves', async () => {
  const [admitted] = readings.series;
  api.on('post', PREVIEW, {
    ...readings,
    series: [
      { ...admitted, channel: 'Temp', column_position: 2 },
      { ...admitted, withheld: 'reported_unit_missing' },
    ],
  });
  openReview();
  await chooseDayFirst();

  await waitFor(() => expect(approveButton()).toBeEnabled());
  const rows = within(screen.getByRole('region', { name: 'Readings' })).getAllByRole('row');
  expect(within(rows[1]).queryByText(/^Withheld/)).not.toBeInTheDocument();
  expect(within(rows[2]).getByText('Withheld: Reported unit missing')).toBeVisible();
});

it.each([
  [{ row: 5, column: 'pH', value: '7,0x' }, ['Row', '5', 'Column', 'pH', 'Cell', '7,0x']],
  [{ bound: 'rows', limit: 200000, found: 250000 }, ['Too large to preview', 'rows', '200,000']],
])('shows a preview refusal by what it names: %o', async (context, shown) => {
  api.on('post', PREVIEW, refused(context));
  openReview();
  await chooseDayFirst();

  const alert = await screen.findByRole('alert');
  for (const text of ['No.', ...shown]) expect(within(alert).getByText(text)).toBeVisible();
  expect(approveButton()).toHaveAccessibleDescription('The file is refused under these answers.');
});

it('shows why a file cannot be reviewed', async () => {
  serveInspection(api, {
    ...delimited,
    container: null,
    header_row: null,
    sample: [],
    proposal: null,
    refusal: {
      code: 'layout_not_tabular',
      message: 'No delimiter splits the rows.',
      context: { reason: 'no_delimiter' },
    },
  });
  openReview();

  const alert = await screen.findByRole('alert');
  expect(within(alert).getByText('This file cannot be reviewed')).toBeVisible();
  expect(within(alert).getByText('No delimiter splits the rows.')).toBeVisible();
});

const keyed: typeof semicolon = {
  ...semicolon,
  proposal: {
    evidence: {},
    fields: {
      ...semicolon.proposal.fields,
      'header.find': ['Timestamp', 'pH', 'Vessel'],
      target: 'timeseries',
    },
    questions: [
      ...semicolon.proposal.questions,
      {
        id: 'q2',
        kind: 'series',
        columns: [2],
        per_column: false,
        evidence: [],
        options: ['B1', 'B2'].map((key) => ({
          id: `2:${key}`,
          label: `Vessel = ${key}`,
          sets: { 'columns.2': { role: 'series_key' }, series: { select: key } },
          explains: 1,
          table: null,
        })),
      },
    ],
  },
};

it('holds Approve until one of several series is chosen', async () => {
  serveInspection(api, keyed);
  openReview();
  await chooseDayFirst();
  expect(approveButton()).toBeDisabled();

  fireEvent.click(screen.getByRole('radio', { name: 'Vessel = B2' }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(previewed(api)[0].layout_profile.series).toEqual({ select: 'B2' });
});

it('splits a file of several series under the layout settled for one of them', async () => {
  api.on('post', SERIES, seriesListing(['B1', 'B2']));
  serveInspection(api, keyed);
  openReview();
  await chooseDayFirst();
  fireEvent.click(screen.getByRole('radio', { name: 'Vessel = B2' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Split into runs' }));

  expect(await screen.findByRole('combobox', { name: 'Destination of B1' })).toHaveValue('none');
  expect(screen.getByRole('combobox', { name: 'Destination of B2' })).toHaveValue('none');
  const settled = previewed(api).at(-1)?.layout_profile;
  const listed = api.lastRequest('post', SERIES);
  expect(listed.pathParams).toEqual({ source_file_id: STAGED });
  expect(listed.body).toEqual({ layout_profile: { ...settled, series: null } });
});

it('reads the sampled elapsed column as a run length under each unit', async () => {
  const unit = (id: string) => ({
    id,
    label: id,
    sets: { 'columns.0': { role: 'time', time: { kind: 'elapsed', unit: id } } },
    explains: null,
    table: null,
  });
  serveInspection(api, {
    ...delimited,
    header_row: 1,
    sample: [
      { row: 1, cells: ['Elapsed', 'OD'] },
      { row: 2, cells: ['0', '0,10'] },
      { row: 3, cells: ['30', '0,12'] },
      { row: 4, cells: ['60', '0,20'] },
    ],
    proposal: {
      evidence: {},
      fields: { ...semicolon.proposal.fields, 'header.find': ['Elapsed', 'OD'] },
      questions: [
        {
          id: 'q1',
          kind: 'elapsed_unit',
          columns: [0],
          per_column: true,
          evidence: [],
          options: ['s', 'min', 'h'].map(unit),
        },
      ],
    },
    refusal: null,
  });
  openReview();

  const question = await screen.findByRole('group', { name: 'Elapsed time unit: Elapsed' });
  expect(within(question).getByText('Rows 2–4')).toBeVisible();
  expect(within(question).getByRole('radio', { name: 'min 60 min' })).toBeVisible();
  expect(within(question).getByRole('radio', { name: 'h 2.5 d' })).toBeVisible();
});

const FEED_ROWS = { column: 0, texts: ['BC12_Feed'] };
const fed: SourceFileInspection = {
  ...delimited,
  header_row: 1,
  sample: [
    { row: 1, cells: ['Sample', 'Time (h)', 'Glucose (g/L)'] },
    { row: 2, cells: ['S1', '0', '40.1'] },
    { row: 3, cells: ['S2', '24', '30.5'] },
    { row: 4, cells: ['BC12_Feed', '', '400'] },
    { row: 5, cells: ['S3', '48', '35'] },
  ],
  proposal: {
    evidence: {},
    fields: {
      ...semicolon.proposal.fields,
      'header.find': ['Sample', 'Time (h)', 'Glucose (g/L)'],
      'number.decimal': '.',
      'columns.0': { role: 'unread', reason: 'text' },
      'columns.1': { role: 'time', time: { kind: 'elapsed', unit: 'h' } },
      'columns.2': { role: 'value', time_column: 1 },
    },
    questions: [
      {
        id: 'q1',
        kind: 'unread_rows',
        columns: [0],
        per_column: false,
        evidence: [{ row: 4, column: 0, text: 'BC12_Feed' }],
        options: [
          {
            id: 'unread',
            label: 'Leave out rows labelled BC12_Feed',
            sets: { unread_rows: FEED_ROWS },
            explains: null,
            table: null,
          },
          {
            id: 'read',
            label: 'Read rows labelled BC12_Feed',
            sets: {},
            explains: null,
            table: null,
          },
        ],
      },
    ],
  },
  refusal: null,
};

it('leaves out the rows with no time when asked, and has no layout that reads them', async () => {
  api.on('post', PREVIEW, {
    ...readings,
    accounting: { ...previewAccounting(), rows_unread: 1, unread_row_numbers: [4] },
  });
  serveInspection(api, fed);
  openReview();
  const question = await screen.findByRole('group', { name: 'Rows with no time' });

  fireEvent.click(within(question).getByRole('radio', { name: 'Read rows labelled BC12_Feed' }));
  expect(approveButton()).toHaveAccessibleDescription(
    'No layout reads the file as “Read rows labelled BC12_Feed”.'
  );
  expect(previewed(api)).toEqual([]);
  fireEvent.click(within(question).getByRole('radio', { name: /^Leave out rows/ }));

  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(previewed(api)[0].layout_profile.unread_rows).toEqual(FEED_ROWS);
  const unread = screen.getByRole('rowheader', { name: 'Unread' });
  expect(unread.closest('tr')).toHaveTextContent('BC12_Feed');
  const cells = within(unread.closest('table') as HTMLTableElement);
  expect(cells.getAllByRole('rowheader').map((heading) => heading.textContent)).toEqual([
    'Header',
    '2',
    '3',
    'Unread',
    '5',
  ]);
  expect(screen.getByText(/1 unread/)).toBeVisible();
});
