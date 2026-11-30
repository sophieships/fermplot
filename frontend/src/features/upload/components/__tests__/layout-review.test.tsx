import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  previewAccounting,
  previewOf,
  seriesListing,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  answerProfileCommands,
  PREVIEW_DIGEST,
  PROFILE_ID,
  REVISION_ID,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { LayoutProposal, SourceFileInspection } from '@/lib/api/endpoints/source-files';
import { APIError } from '@/lib/api/errors';
import { draftLayout } from '../../lib/layout-answers';
import { LayoutReview } from '../layout-review';

const api = vi.hoisted(() => ({
  stage: vi.fn(),
  inspect: vi.fn(),
  preview: vi.fn(),
  series: vi.fn(),
}));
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
const DAY_FIRST = { role: 'time', time: { kind: 'timestamp', format: 'dd.mm.yyyy hh:mm:ss' } };

const delimited = {
  id: STAGED,
  sha256: 'a'.repeat(64),
  layout_fingerprint: null,
  matches_limited: false,
  schema_version: 1,
  container: { kind: 'delimited', encoding: 'utf-8', delimiter: 'semicolon' },
  sheets: [],
  groups: [],
  channels: [],
  matches: [],
} satisfies Partial<SourceFileInspection>;

const semicolon: SourceFileInspection & { proposal: LayoutProposal } = {
  ...delimited,
  header_row: 3,
  sample: [
    { row: 3, cells: ['Timestamp', 'pH'] },
    { row: 4, cells: ['01.11.2026 13:00:00', '7,01'] },
    { row: 5, cells: ['02.11.2026 13:10:00', '7,05'] },
  ],
  proposal: {
    evidence: {},
    fields: {
      grammar_version: 1,
      'container.kind': 'delimited',
      'container.delimiter': 'semicolon',
      'header.find': ['Timestamp', 'pH'],
      'number.decimal': ',',
      'columns.1': { role: 'value', time_column: 0 },
    },
    questions: [
      {
        id: 'q1',
        kind: 'date_order',
        columns: [0],
        per_column: true,
        evidence: [
          { row: 4, column: 0, text: '01.11.2026 13:00:00' },
          { row: 5, column: 0, text: '02.11.2026 13:10:00' },
        ],
        options: [
          {
            id: 'day_first',
            label: 'Day first',
            sets: { 'columns.0': DAY_FIRST },
            explains: null,
            table: null,
          },
          { id: 'month_first', label: 'Month first', sets: {}, explains: null, table: null },
        ],
      },
    ],
  },
  refusal: null,
};

const readings = previewOf({
  series: [
    {
      channel: 'pH',
      column_position: 1,
      unit_symbol: null,
      record_count: 2,
      first: {
        row: 4,
        time_hours: 0,
        ts_utc: '2026-11-01T13:00:00Z',
        value_raw: '7,01',
        value: 7.01,
      },
      last: {
        row: 5,
        time_hours: 24.17,
        ts_utc: '2026-11-02T13:10:00Z',
        value_raw: '7,05',
        value: 7.05,
      },
      binding: null,
      ignore_reason: null,
      withheld: null,
    },
  ],
  accounting: previewAccounting(),
  preview_digest: PREVIEW_DIGEST,
});

function refused(context: Record<string, unknown>) {
  return {
    ...readings,
    series: [],
    accounting: null,
    refusal: { code: 'x', message: 'No.', context },
  };
}

const onUpload = vi.fn();

function openReview(inspection: object = semicolon) {
  api.inspect.mockResolvedValue(inspection);
  const client = createTestQueryClient();
  render(
    <QueryClientProvider client={client}>
      <LayoutReview
        file={new File(['Timestamp;pH'], 'export.csv')}
        timezone="UTC"
        busy={false}
        blockedReason={null}
        onUpload={onUpload}
      />
    </QueryClientProvider>
  );
  fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
}

function chooseDayFirst() {
  return screen.findByRole('radio', { name: /^Day first/ }).then(fireEvent.click);
}

beforeEach(() => {
  vi.clearAllMocks();
  api.stage.mockResolvedValue(stagedReceipt(STAGED));
  api.preview.mockResolvedValue(readings);
  answerProfileCommands(profiles);
});

it('saves the readings shown as an approved profile and uploads under it', async () => {
  openReview();
  await screen.findByRole('heading', { name: 'Review the layout' });
  const approve = screen.getByRole('button', { name: 'Approve' });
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
  const [id, body] = api.preview.mock.calls[0];
  expect(id).toBe(STAGED);
  expect(body.layout_profile.columns).toEqual([DAY_FIRST, { role: 'value', time_column: 0 }]);
  expect(profiles.create).toHaveBeenCalledWith(
    {
      name: 'export',
      source_file_id: STAGED,
      timezone: 'UTC',
      layout: body.layout_profile,
      channels: {},
    },
    expect.any(String)
  );
  expect(profiles.approve).toHaveBeenCalledWith(
    PROFILE_ID,
    REVISION_ID,
    { preview_digest: PREVIEW_DIGEST, source_file_id: STAGED },
    expect.any(String)
  );
  expect(screen.queryByRole('button', { name: 'Split into runs' })).not.toBeInTheDocument();
});

it('marks only the series run data would withhold, and still approves', async () => {
  const [admitted] = readings.series;
  api.preview.mockResolvedValue({
    ...readings,
    series: [
      { ...admitted, channel: 'Temp', column_position: 2 },
      { ...admitted, withheld: 'reported_unit_missing' },
    ],
  });
  openReview();
  await chooseDayFirst();

  await waitFor(() => expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled());
  const rows = within(screen.getByRole('region', { name: 'Readings' })).getAllByRole('row');
  expect(within(rows[1]).queryByText(/^Withheld/)).not.toBeInTheDocument();
  expect(within(rows[2]).getByText('Withheld: Reported unit missing')).toBeVisible();
});

it('names the answer no profile reads and previews nothing', async () => {
  openReview();
  fireEvent.click(await screen.findByRole('radio', { name: /^Month first/ }));

  expect(screen.getByRole('button', { name: 'Approve' })).toHaveAccessibleDescription(
    'No layout reads the file as “Month first”.'
  );
  expect(api.preview).not.toHaveBeenCalled();
});

it.each([
  [{ row: 5, column: 'pH', value: '7,0x' }, ['Row', '5', 'Column', 'pH', 'Cell', '7,0x']],
  [{ bound: 'rows', limit: 200000, found: 250000 }, ['Too large to preview', 'rows', '200,000']],
])('shows a preview refusal by what it names: %o', async (context, shown) => {
  api.preview.mockResolvedValue(refused(context));
  openReview();
  await chooseDayFirst();

  const alert = await screen.findByRole('alert');
  for (const text of ['No.', ...shown]) expect(within(alert).getByText(text)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Approve' })).toHaveAccessibleDescription(
    'The file is refused under these answers.'
  );
});

const overBound = new APIError(413, 'Content Too Large', {
  detail: {
    code: 'preview_bound_exceeded',
    message: 'Too big.',
    bound: 'records',
    limit: 200000,
    found: 250000,
  },
});

it('names the bound a file is over when its preview is refused as too large', async () => {
  api.preview.mockRejectedValue(overBound);
  openReview();
  await chooseDayFirst();

  const alert = await screen.findByRole('alert');
  for (const text of ['Too large to preview', 'Too big.', 'records', '200,000', '250,000']) {
    expect(within(alert).getByText(text)).toBeVisible();
  }
  expect(screen.getByRole('button', { name: 'Approve' })).toHaveAccessibleDescription(
    'The file is too large to preview.'
  );
});

it('names the bound a file is over when its inspection is refused as too large', async () => {
  openReview();
  api.inspect.mockRejectedValue(overBound);

  const alert = await screen.findByRole('alert');
  expect(within(alert).getByText('Too large to preview')).toBeVisible();
  expect(within(alert).getByText('250,000')).toBeVisible();
});

it('shows why a file cannot be reviewed', async () => {
  openReview({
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

  const alert = await screen.findByRole('alert');
  expect(within(alert).getByText('This file cannot be reviewed')).toBeVisible();
  expect(within(alert).getByText('No delimiter splits the rows.')).toBeVisible();
});

const keyed = {
  ...semicolon,
  proposal: {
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
        })),
      },
    ],
  },
};

it('holds Approve until one of several series is chosen', async () => {
  openReview(keyed);
  await chooseDayFirst();
  expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();

  fireEvent.click(screen.getByRole('radio', { name: 'Vessel = B2' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled());
  expect(api.preview.mock.calls[0][1].layout_profile.series).toEqual({ select: 'B2' });
});

it('splits a file of several series under the layout settled for one of them', async () => {
  api.series.mockResolvedValue(seriesListing(['B1', 'B2']));
  openReview(keyed);
  await chooseDayFirst();
  fireEvent.click(screen.getByRole('radio', { name: 'Vessel = B2' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Split into runs' }));

  expect(await screen.findByRole('combobox', { name: 'Destination of B1' })).toHaveValue('none');
  expect(screen.getByRole('combobox', { name: 'Destination of B2' })).toHaveValue('none');
  const settled = api.preview.mock.calls.at(-1)?.[1].layout_profile;
  expect(api.series).toHaveBeenCalledWith(
    STAGED,
    { layout_profile: { ...settled, series: null } },
    expect.anything()
  );
});

it('reads the sampled elapsed column as a run length under each unit', async () => {
  const unit = (id: string) => ({
    id,
    label: id,
    sets: { 'columns.0': { role: 'time', time: { kind: 'elapsed', unit: id } } },
    explains: null,
  });
  openReview({
    ...delimited,
    header_row: 1,
    sample: [
      { row: 1, cells: ['Elapsed', 'OD'] },
      { row: 2, cells: ['0', '0,10'] },
      { row: 3, cells: ['30', '0,12'] },
      { row: 4, cells: ['60', '0,20'] },
    ],
    proposal: {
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

  const question = await screen.findByRole('group', { name: 'Elapsed time unit: Elapsed' });
  expect(within(question).getByText('Rows 2–4')).toBeVisible();
  expect(within(question).getByRole('radio', { name: 'min 60 min' })).toBeVisible();
  expect(within(question).getByRole('radio', { name: 'h 2.5 d' })).toBeVisible();
});

const FEED_ROWS = { column: 0, texts: ['BC12_Feed'] };
const fed = {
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
          },
          { id: 'read', label: 'Read rows labelled BC12_Feed', sets: {}, explains: null },
        ],
      },
    ],
  },
  refusal: null,
};

it('leaves out the rows with no time when asked, and has no layout that reads them', async () => {
  openReview(fed);
  const question = await screen.findByRole('group', { name: 'Rows with no time' });

  fireEvent.click(within(question).getByRole('radio', { name: 'Read rows labelled BC12_Feed' }));
  expect(screen.getByRole('button', { name: 'Approve' })).toHaveAccessibleDescription(
    'No layout reads the file as “Read rows labelled BC12_Feed”.'
  );
  expect(api.preview).not.toHaveBeenCalled();
  fireEvent.click(within(question).getByRole('radio', { name: /^Leave out rows/ }));

  await waitFor(() => expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled());
  expect(api.preview.mock.calls[0][1].layout_profile.unread_rows).toEqual(FEED_ROWS);
});

it('marks in place the rows the preview leaves unread', async () => {
  api.preview.mockResolvedValue({
    ...readings,
    accounting: { ...previewAccounting(), rows_unread: 1, unread_row_numbers: [4] },
  });
  openReview(fed);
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
  api.preview.mockResolvedValue({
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
  openReview(fed);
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
  api.preview.mockResolvedValue({
    ...readings,
    accounting: { ...previewAccounting(), rows_unread: 1, unread_row_numbers: [4] },
  });
  openReview(fed);
  fireEvent.click(await screen.findByRole('radio', { name: /^Leave out rows/ }));
  await screen.findByRole('rowheader', { name: 'Unread' });
  let inspected: (inspection: typeof fed) => void = () => {};
  api.inspect.mockImplementationOnce(
    () => new Promise<typeof fed>((resolve) => (inspected = resolve))
  );

  fireEvent.change(screen.getByRole('spinbutton', { name: 'Header row' }), {
    target: { value: '2' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

  await waitFor(() =>
    expect(screen.getByRole('region', { name: 'Readings' })).toHaveAttribute('aria-busy', 'true')
  );
  expect(screen.queryByRole('rowheader', { name: 'Unread' })).not.toBeInTheDocument();
  await act(async () => inspected(fed));
});

it.each(['__proto__', 'future_question'])(
  'keeps answers and approval disabled when the question kind is %s',
  async (kind) => {
    const inspection = structuredClone(semicolon);
    Reflect.set(inspection.proposal.questions[0], 'kind', kind);

    openReview(inspection);

    const group = await screen.findByRole('group', { name: 'Layout question: Timestamp' });
    const dayFirst = within(group).getByRole('radio', { name: 'Day first' });
    expect(dayFirst).toBeVisible();
    for (const option of within(group).getAllByRole('radio')) expect(option).toBeDisabled();
    fireEvent.click(dayFirst);
    const approve = screen.getByRole('button', { name: 'Approve' });
    expect(approve).toBeDisabled();
    expect(approve).toHaveAccessibleDescription('Unknown layout question');
    fireEvent.click(approve);
    expect(api.preview).not.toHaveBeenCalled();
    expect(profiles.create).not.toHaveBeenCalled();
    expect(onUpload).not.toHaveBeenCalled();

    const stale = draftLayout(inspection.proposal, { 'q1:0': 'day_first' });
    expect(stale.fields['columns.0']).toBeUndefined();
    expect(stale.profile).toBeNull();
  }
);
