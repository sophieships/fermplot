import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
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
  INSPECTION,
  inspectionReply,
  PREVIEW,
  PROFILES,
  previewed,
  replayKey,
  SERIES,
  settle,
} from '../../__tests__/upload-api';
import { draftLayout } from '../../lib/layout-answers';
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
  expect(screen.getByText('01.11.2026 13:00:00 · 02.11.2026 13:10:00')).toBeVisible();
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

it('shows omitted constants and saves an optional identifier without requiring an answer', async () => {
  const header = ['Timestamp', 'pH', 'Status'];
  const unread = { role: 'unread', reason: 'text' };
  serveInspection(api, {
    ...semicolon,
    sample: [{ row: 3, cells: header }],
    proposal: {
      evidence: {},
      fields: {
        ...semicolon.proposal.fields,
        'header.find': header,
        'columns.0': DAY_FIRST,
        'columns.2': unread,
      },
      questions: [],
      defaults: [
        {
          id: 'columns.2',
          kind: 'identifier',
          columns: [2],
          per_column: false,
          evidence: [{ row: 4, column: 2, text: 'released' }],
          options: [
            {
              id: 'unread',
              label: 'Not imported',
              sets: { 'columns.2': unread },
              table: null,
              explains: null,
            },
            {
              id: 'identifier',
              label: 'Identifier',
              sets: { 'columns.2': { role: 'identifier' } },
              table: null,
              explains: null,
            },
          ],
        },
      ],
    },
  });
  openReview();
  const choice = await screen.findByRole('combobox', { name: 'Status: released' });
  expect(choice).toHaveDisplayValue('Not imported');
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.change(choice, { target: { value: 'identifier' } });
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.click(approveButton());
  await waitFor(() =>
    expect(createdProfiles(api)[0].layout.columns).toEqual([
      DAY_FIRST,
      { role: 'value', time_column: 0 },
      { role: 'identifier' },
    ])
  );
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

it('explains how to repair a missing time column without offering a dead-end choice', async () => {
  serveInspection(api, {
    ...semicolon,
    proposal: {
      ...semicolon.proposal,
      questions: [
        {
          id: 'time',
          kind: 'time_column',
          columns: [],
          per_column: false,
          evidence: [],
          options: [
            { id: 'none', label: 'No readable time', sets: {}, explains: null, table: null },
          ],
        },
      ],
    },
  });
  openReview();

  const approve = await screen.findByRole('button', { name: 'Approve' });
  expect(approve).toBeDisabled();
  expect(approve).toHaveAccessibleDescription(/No time column recognized.*Time \(h\)/);
  expect(screen.queryByRole('radio')).not.toBeInTheDocument();
  expect(previewed(api)).toEqual([]);
});

it('names the answer no profile reads and previews nothing', async () => {
  openReview();
  expect(await screen.findByRole('radio', { name: /^Month first/ })).toBeDisabled();
  expect(previewed(api)).toEqual([]);
});

it.each([
  [{ row: 5, column: 'pH', value: '7,0x' }, ['Row', '5', 'Column', 'pH', 'Cell', '7,0x']],
  [{ bound: 'rows', limit: 200000, found: 250000 }, ['Too large to preview', 'Rows', '200,000']],
])('shows a preview refusal by what it names: %o', async (context, shown) => {
  api.on('post', PREVIEW, refused(context));
  openReview();
  await chooseDayFirst();

  const alert = await screen.findByRole('alert');
  for (const text of ['No.', ...shown]) expect(within(alert).getByText(text)).toBeVisible();
  expect(approveButton()).toHaveAccessibleDescription('The file is refused under these answers.');
});

const overBound = refusal(413, {
  code: 'preview_bound_exceeded',
  message: 'Too big.',
  bound: 'records',
  limit: 200000,
  found: 250000,
});

it('names the bound a file is over when its preview is refused as too large', async () => {
  api.on('post', PREVIEW, overBound);
  openReview();
  await chooseDayFirst();

  const alert = await screen.findByRole('alert');
  for (const text of ['Too large to preview', 'Too big.', 'Records', '200,000', '250,000']) {
    expect(within(alert).getByText(text)).toBeVisible();
  }
  expect(approveButton()).toHaveAccessibleDescription('The file is too large to preview.');
});

it('names the bound a file is over when its inspection is refused as too large', async () => {
  api.on('get', INSPECTION, overBound);
  openReview();

  const alert = await screen.findByRole('alert');
  expect(within(alert).getByText('Too large to preview')).toBeVisible();
  expect(within(alert).getByText('250,000')).toBeVisible();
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

it('keeps many vessel names in one list and previews only the selected vessel', async () => {
  const series = keyed.proposal.questions[1];
  const options = ['A1', 'A2', 'A3', 'A4', 'B1', 'B2', 'B3', 'B4'].map((key) => ({
    id: '2:' + key,
    label: 'Vessel = ' + key,
    sets: { 'columns.2': { role: 'series_key' }, series: { select: key } },
    explains: 1,
    table: null,
  }));
  serveInspection(api, {
    ...keyed,
    proposal: {
      ...keyed.proposal,
      questions: [...semicolon.proposal.questions, { ...series, options }],
    },
  });
  openReview();
  await chooseDayFirst();
  const selection = screen.getByRole('combobox', { name: 'Which series should be read?' });
  expect(selection).toHaveValue('');
  fireEvent.change(selection, { target: { value: '2:B4' } });
  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(previewed(api)[0].layout_profile.series).toEqual({ select: 'B4' });
});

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
  serveInspection(api, fed);
  openReview();
  const question = await screen.findByRole('group', { name: 'Rows with no time' });

  expect(
    within(question).getByRole('radio', { name: /^Read rows labelled BC12_Feed/ })
  ).toBeDisabled();
  expect(previewed(api)).toEqual([]);
  fireEvent.click(within(question).getByRole('radio', { name: /^Leave out rows/ }));

  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(previewed(api)[0].layout_profile.unread_rows).toEqual(FEED_ROWS);
});

it('marks in place the rows the preview leaves unread', async () => {
  api.on('post', PREVIEW, {
    ...readings,
    accounting: { ...previewAccounting(), rows_unread: 1, unread_row_numbers: [4] },
  });
  serveInspection(api, fed);
  openReview();
  const question = await screen.findByRole('group', { name: 'Rows with no time' });
  expect(screen.queryByRole('rowheader', { name: 'Unread' })).not.toBeInTheDocument();

  fireEvent.click(within(question).getByRole('radio', { name: /^Leave out rows/ }));

  const unread = await screen.findByRole('rowheader', { name: 'Unread' });
  const cells = within(unread.closest('table') as HTMLTableElement);
  const shown = cells.getAllByRole('rowheader').map((heading) => heading.textContent);
  expect(shown).toEqual(['Header', '2', '3', 'Unread', '5']);
  expect(within(unread.closest('tr') as HTMLTableRowElement).getByText('BC12_Feed')).toBeVisible();
  expect(screen.getByText(/1 unread/)).toBeVisible();
});

it('shows each unread row past the sample after it, under its row number', async () => {
  api.on('post', PREVIEW, {
    ...readings,
    accounting: {
      ...previewAccounting(),
      rows_unread: 2,
      unread_row_numbers: [4, 26],
      unread_sample: [
        { row: 4, cells: ['BC12_Feed', '', '400'] },
        { row: 26, cells: ['BC12_Feed', '', '410'] },
      ],
    },
  });
  serveInspection(api, fed);
  openReview();
  const question = await screen.findByRole('group', { name: 'Rows with no time' });
  expect(screen.queryByRole('rowheader', { name: '26 Unread' })).not.toBeInTheDocument();

  fireEvent.click(within(question).getByRole('radio', { name: /^Leave out rows/ }));

  const past = await screen.findByRole('rowheader', { name: '26 Unread' });
  const table = within(past.closest('table') as HTMLTableElement);
  const shown = table.getAllByRole('rowheader').map((heading) => heading.textContent);
  expect(shown).toEqual(['Header', '2', '3', 'Unread', '5', '26 Unread']);
  const row = within(past.closest('tr') as HTMLTableRowElement);
  const cells = row.getAllByRole('cell').map((cell) => cell.textContent);
  expect(cells).toEqual(['BC12_Feed', '', '410']);
});

it('marks no row unread while another header is being inspected', async () => {
  api.on('post', PREVIEW, {
    ...readings,
    accounting: { ...previewAccounting(), rows_unread: 1, unread_row_numbers: [4] },
  });
  serveInspection(api, fed);
  openReview();
  fireEvent.click(await screen.findByRole('radio', { name: /^Leave out rows/ }));
  await screen.findByRole('rowheader', { name: 'Unread' });
  const inspected = deferredReply<ReturnType<typeof inspectionReply>>();
  api.on('get', INSPECTION, inspected.promise);

  fireEvent.change(screen.getByRole('spinbutton', { name: 'Header row' }), {
    target: { value: '2' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

  await waitFor(() =>
    expect(screen.getByRole('region', { name: 'Readings' })).toHaveAttribute('aria-busy', 'true')
  );
  expect(screen.queryByRole('rowheader', { name: 'Unread' })).not.toBeInTheDocument();
  inspected.resolve(inspectionReply(fed));
  await settle();
});

it.each(['__proto__', 'future_question'])(
  'keeps answers and approval disabled when the question kind is %s',
  async (kind) => {
    const inspection = structuredClone(semicolon);
    Reflect.set(inspection.proposal.questions[0], 'kind', kind);

    serveInspection(api, inspection);
    openReview();

    const group = await screen.findByRole('group', { name: 'Layout question: Timestamp' });
    const dayFirst = within(group).getByRole('radio', { name: 'Day first' });
    expect(dayFirst).toBeVisible();
    for (const option of within(group).getAllByRole('radio')) expect(option).toBeDisabled();
    fireEvent.click(dayFirst);
    const approve = approveButton();
    expect(approve).toBeDisabled();
    expect(approve).toHaveAccessibleDescription('Unknown layout question');
    fireEvent.click(approve);
    expect(previewed(api)).toEqual([]);
    expect(createdProfiles(api)).toEqual([]);
    expect(onUpload).not.toHaveBeenCalled();

    const stale = draftLayout(inspection.proposal, { 'q1:0': 'day_first' });
    expect(stale.fields['columns.0']).toBeUndefined();
    expect(stale.profile).toBeNull();
  }
);

it('shows why the inspection failed and reads the file again on retry', async () => {
  api.on(
    'get',
    INSPECTION,
    inTurn(refusal(500, 'Inspection unavailable'), inspectionReply(semicolon))
  );
  openReview();

  expect(await screen.findByText('Inspection unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('heading', { name: 'Review the layout' })).toBeVisible();
});

it('shows why the preview failed and reads it again on retry', async () => {
  api.on('post', PREVIEW, inTurn(refusal(500, 'Preview unavailable'), readings));
  openReview();
  await chooseDayFirst();

  const alert = await screen.findByRole('alert');
  expect(within(alert).getByText('Preview unavailable')).toBeVisible();
  fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('requires a choice between conflicting draw results and sends only that choice', async () => {
  const digest = 'a'.repeat(64);
  serveInspection(api, {
    ...fed,
    sample: [
      { row: 1, cells: ['Sample', 'Time (h)', 'Glucose (g/L)'] },
      { row: 2, cells: ['V01-S03', '1.95', '20.857'] },
      { row: 3, cells: ['V01-S03', '1.95', '20.891'] },
    ],
    proposal: {
      fields: {
        ...semicolon.proposal.fields,
        'header.find': ['Sample', 'Time (h)', 'Glucose (g/L)'],
        'number.decimal': '.',
        'columns.0': { role: 'unread', reason: 'text' },
        'columns.1': { role: 'time', time: { kind: 'elapsed', unit: 'h' } },
        'columns.2': { role: 'value', time_column: 1 },
      },
      evidence: {},
      questions: [
        {
          id: 'q1',
          kind: 'sample_result',
          columns: [2],
          per_column: false,
          evidence: [{ row: 2, column: 0, text: 'V01-S03' }],
          options: [2, 3].map((row) => ({
            id: String(row),
            label: row === 2 ? 'Row 2 · 20.857' : 'Row 3 · 20.891',
            sets: { [`row_choices.${digest}`]: row },
            table: null,
            explains: null,
          })),
        },
      ],
    },
  });
  openReview();
  const question = await screen.findByRole('group', { name: 'Which row counts for this sample?' });
  expect(approveButton()).toBeDisabled();
  expect(within(question).getByText('V01-S03')).toBeVisible();
  fireEvent.click(within(question).getByRole('radio', { name: 'Row 3 · 20.891' }));
  await waitFor(() =>
    expect(previewed(api)[0]?.layout_profile.row_choices).toEqual({ [digest]: 3 })
  );
});
