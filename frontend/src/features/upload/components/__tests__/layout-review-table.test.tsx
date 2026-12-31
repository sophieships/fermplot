import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it } from 'vitest';
import {
  type ApiFetchStub,
  deferredReply,
  inTurn,
  type RecordedRequest,
  refusal,
} from '@/__tests__/fetch-stub';
import {
  headerRowOutOfRange,
  offlineTableInspection,
  previewOf,
  readmeInspection,
  workbookInspection,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import type {
  LayoutQuestion,
  SourceFilePreview,
  WorkbookSheet,
} from '@/lib/api/endpoints/source-files';
import {
  createdProfiles,
  INSPECTION,
  inspectedTables,
  inspectionReply,
  PREVIEW,
  previewed,
  settle,
} from '../../__tests__/upload-api';
import { STAGED } from './layout-review-fixtures';
import {
  approveButton,
  onUpload,
  openReview,
  serveInspection,
  stubReviewApi,
} from './layout-review-harness';

type Inspection = ReturnType<typeof inspectionReply>;

let api: ApiFetchStub;

async function approvedLayout() {
  await waitFor(() => expect(onUpload).toHaveBeenCalledTimes(1));
  return createdProfiles(api)[0].layout;
}

function inspectedTable({ query }: RecordedRequest) {
  const row = query.get('header_row');
  if (row === '99') return refusal(422, headerRowOutOfRange.detail);
  if (query.get('sheet') === 'Readme') return inspectionReply(readmeInspection);
  return inspectionReply(row === '1' ? offlineTableInspection : workbookInspection);
}

const openWorkbook = () => openReview('Run 7.xlsx');

function setHeaderRow(row: string) {
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Header row' }), {
    target: { value: row },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
}

beforeEach(() => {
  api = stubReviewApi();
  api.on('get', INSPECTION, inspectedTable);
  api.on('post', PREVIEW, previewOf());
});

it('names the bound of a header row past the sheet and keeps the table it had', async () => {
  openWorkbook();
  expect(await screen.findByRole('spinbutton', { name: 'Header row' })).toHaveValue(8);

  setHeaderRow('99');

  const alert = await screen.findByRole('alert');
  const message = "Row 99 of sheet 'Vessel 1' is blank or past its last row, 48";
  for (const text of ['Header row out of range', message, '99', '48']) {
    expect(within(alert).getByText(text)).toBeVisible();
  }
  expect(screen.getByRole('cell', { name: 'Temp (°C)' })).toBeVisible();
  expect(inspectedTables(api).at(-1)).toEqual({
    source_file_id: STAGED,
    sheet: 'Vessel 1',
    header_row: '99',
  });
});

it('drafts from a header row set by hand and approves what it reads', async () => {
  openWorkbook();
  await screen.findByRole('spinbutton', { name: 'Header row' });

  setHeaderRow('1');

  expect(await screen.findByRole('cell', { name: 'OD600' })).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Header row' })).toHaveValue(1);
  const approve = approveButton();
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);

  const profile = await approvedLayout();
  expect(profile.container).toEqual({ kind: 'workbook', sheet: 'Vessel 1', header_rows: 1 });
  expect(profile.header).toEqual({ find: ['Time (h)', 'OD600'] });
});

it('marks hidden, unlikely and chart sheets and keeps unreadable ones unchosen', async () => {
  const [, ...rest] = workbookInspection.sheets;
  const broken: WorkbookSheet = {
    ...rest[0],
    name: 'Raw',
    rows: 0,
    columns: 0,
    unlikely: 'unreadable',
    tables: [],
    refusal: { code: 'layout_workbook_invalid', message: 'Sheet Raw is unreadable.', context: {} },
  };
  serveInspection(api, { ...workbookInspection, sheets: [...workbookInspection.sheets, broken] });
  openWorkbook();

  const sheets = within(await screen.findByRole('group', { name: 'Sheet' }));
  expect(sheets.getByRole('radio', { name: /^Vessel 1\s+Layout 1$/ })).toBeChecked();
  expect(sheets.getByRole('radio', { name: /^Vessel 2\s+Hidden\s+Layout 1$/ })).toBeEnabled();
  expect(sheets.getByRole('radio', { name: /^Readme\s+Unlikely by name$/ })).toBeEnabled();
  const chart = sheets.getByRole('radio', { name: /^Chart1\s+Chart$/ });
  expect(chart).toBeDisabled();
  expect(chart).toHaveAccessibleDescription('A chart sheet holds no cells.');
  const raw = sheets.getByRole('radio', { name: /^Raw\s+Unreadable$/ });
  expect(raw).toBeDisabled();
  expect(raw).toHaveAccessibleDescription(
    'Sheet Raw is unreadable. Save a fresh .xlsx copy without password protection.'
  );
});

it('asks for the table before any other question and reads the drafted one', async () => {
  const decimal: LayoutQuestion = {
    id: 'q2',
    kind: 'decimal',
    columns: [1],
    per_column: false,
    evidence: [],
    options: [
      { id: '.', label: 'Point', sets: { 'number.decimal': '.' }, explains: null, table: null },
    ],
  };
  const { proposal } = workbookInspection;
  serveInspection(api, {
    ...workbookInspection,
    proposal: { ...proposal, questions: [...proposal.questions, decimal] },
  });
  openWorkbook();

  const tables = within(await screen.findByRole('group', { name: 'Table' }));
  const drafted = tables.getByRole('radio', { name: /^A8:C48\s+Times$/ });
  expect(drafted).not.toBeChecked();
  expect(tables.getByRole('radio', { name: /^A1:B6\s+Times$/ })).not.toBeChecked();
  expect(screen.queryByRole('group', { name: 'Decimal separator' })).not.toBeInTheDocument();
  expect(approveButton()).toHaveAccessibleDescription('Choose the table to read.');

  fireEvent.click(drafted);
  expect(drafted).toBeChecked();
  fireEvent.click(screen.getByRole('radio', { name: 'Point' }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.click(approveButton());

  expect(inspectedTables(api)).toHaveLength(1);
  const profile = await approvedLayout();
  expect(profile.container).toEqual({ kind: 'workbook', sheet: 'Vessel 1', header_rows: 1 });
  expect(profile.header).toEqual({ find: ['Time (h)', 'Temp (°C)', 'pH'] });
});

it('inspects again from another table and drafts from it', async () => {
  openWorkbook();
  const tables = within(await screen.findByRole('group', { name: 'Table' }));

  fireEvent.click(tables.getByRole('radio', { name: /^A1:B6/ }));

  expect(await screen.findByRole('cell', { name: 'OD600' })).toBeVisible();
  expect(inspectedTables(api).at(-1)).toEqual({
    source_file_id: STAGED,
    sheet: 'Vessel 1',
    header_row: '1',
  });
  expect(screen.getByRole('radio', { name: /^A1:B6/ })).toBeChecked();
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.click(approveButton());
  expect((await approvedLayout()).header).toEqual({ find: ['Time (h)', 'OD600'] });
});

it('shows why a chosen sheet has no table and keeps the other sheets to choose', async () => {
  openWorkbook();
  fireEvent.click(await screen.findByRole('radio', { name: /^Readme/ }));

  const alert = await screen.findByRole('alert');
  expect(within(alert).getByText('This sheet cannot be reviewed')).toBeVisible();
  const message = "Sheet 'Readme' holds no header above rows of readings";
  expect(within(alert).getByText(message)).toBeVisible();
  expect(screen.getByRole('radio', { name: /^Readme/ })).toBeChecked();
  expect(screen.getByRole('spinbutton', { name: 'Header row' })).toHaveValue(null);

  fireEvent.click(screen.getByRole('radio', { name: /^Vessel 1/ }));
  expect(await screen.findByRole('group', { name: 'Table' })).toBeVisible();
  expect(inspectedTables(api).at(-1)).toEqual({ source_file_id: STAGED, sheet: 'Vessel 1' });
});

it('moves the header row on the sheet being switched to, not the one last read', async () => {
  const switched = deferredReply<Inspection>();
  openWorkbook();
  await screen.findByRole('group', { name: 'Table' });

  api.on('get', INSPECTION, inTurn(switched.promise, inspectionReply(workbookInspection)));
  fireEvent.click(screen.getByRole('radio', { name: /^Vessel 2/ }));
  await waitFor(() => expect(screen.getByRole('radio', { name: /^Vessel 2/ })).toBeChecked());
  setHeaderRow('1');

  await waitFor(() =>
    expect(inspectedTables(api).at(-1)).toEqual({
      source_file_id: STAGED,
      sheet: 'Vessel 2',
      header_row: '1',
    })
  );
  switched.resolve(inspectionReply(workbookInspection));
  await settle();
});

it('holds Approve while the readings shown are of another table', async () => {
  const offline = deferredReply<Inspection>();
  const offlineReadings = deferredReply<SourceFilePreview>();
  api.on('post', PREVIEW, ({ body }) =>
    JSON.stringify(body).includes('OD600') ? offlineReadings.promise : previewOf()
  );
  openWorkbook();
  fireEvent.click(await screen.findByRole('radio', { name: /^A8:C48/ }));
  await waitFor(() => expect(approveButton()).toBeEnabled());

  api.on('get', INSPECTION, offline.promise);
  fireEvent.click(screen.getByRole('radio', { name: /^A1:B6/ }));
  await waitFor(() =>
    expect(approveButton()).toHaveAccessibleDescription('Reading the chosen table…')
  );
  expect(screen.getByRole('region', { name: 'Readings' })).toHaveAttribute('aria-busy', 'true');

  offline.resolve(inspectionReply(offlineTableInspection));
  expect(await screen.findByRole('cell', { name: 'OD600' })).toBeVisible();
  expect(approveButton()).toHaveAccessibleDescription('Reading the file under these answers…');
  fireEvent.click(approveButton());
  expect(createdProfiles(api)).toEqual([]);

  offlineReadings.resolve(previewOf());
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.click(approveButton());
  expect((await approvedLayout()).header).toEqual({ find: ['Time (h)', 'OD600'] });
});

it('counts a two-row header from its first row, not as preamble', async () => {
  const { container } = workbookInspection;
  serveInspection(api, {
    ...workbookInspection,
    container: { ...container, header_rows: 2 },
    header_row: 7,
  });
  openWorkbook();

  expect(await screen.findByRole('rowheader', { name: '1–6' })).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Header row' })).toHaveValue(7);
});

it('shows an unrecognized sheet type as unavailable and describes an unrecognized sheet status', async () => {
  const sheets = structuredClone(workbookInspection.sheets);
  Reflect.set(sheets[0], 'kind', 'macro');
  Reflect.set(sheets[1], 'unlikely', '__proto__');

  serveInspection(api, { ...workbookInspection, sheets });
  openWorkbook();

  expect(await screen.findByText('This sheet type cannot be selected.')).toBeVisible();
  expect(screen.getByRole('radio', { name: /^Readme/ })).toBeDisabled();
  expect(screen.getByText('Unknown sheet status')).toBeVisible();
});

it.each(['__proto__', 'external_workbook'])(
  'clears table choices and blocks approval when the container kind is %s',
  async (kind) => {
    const unfamiliar = structuredClone(offlineTableInspection);
    if (unfamiliar.container === null) throw new Error('Workbook container missing');
    Reflect.set(unfamiliar.container, 'kind', kind);
    api.on('get', INSPECTION, (request) =>
      request.query.get('sheet') === 'Vessel 2'
        ? inspectionReply(unfamiliar)
        : inspectedTable(request)
    );
    openWorkbook();

    const sheets = within(await screen.findByRole('group', { name: 'Sheet' }));
    expect(sheets.getByRole('radio', { name: /^Vessel 1/ })).toBeChecked();
    expect(screen.getByRole('group', { name: 'Table' })).toBeVisible();
    fireEvent.click(sheets.getByRole('radio', { name: /^Vessel 2/ }));

    expect(await screen.findByText('Unknown file container type')).toBeVisible();
    const currentSheets = within(screen.getByRole('group', { name: 'Sheet' }));
    for (const radio of currentSheets.getAllByRole('radio')) expect(radio).not.toBeChecked();
    expect(screen.queryByRole('group', { name: 'Table' })).toBeNull();
    expect(screen.queryByRole('spinbutton', { name: 'Header row' })).toBeNull();
    const approve = approveButton();
    expect(approve).toBeDisabled();
    fireEvent.click(approve);
    expect(previewed(api)).toEqual([]);
    expect(createdProfiles(api)).toEqual([]);
    expect(onUpload).not.toHaveBeenCalled();
  }
);

it('cancels a pending preview when another table replaces it', async () => {
  const job = '/api/source-files/{source_file_id}/jobs/{job_id}';
  api.on('post', PREVIEW, { job_id: 'previous', state: 'running' });
  api.on('delete', job, new Response(null, { status: 204 }));
  openWorkbook();
  await screen.findByRole('spinbutton', { name: 'Header row' });
  setHeaderRow('1');
  await screen.findByText('Reading file…');
  api.on('post', PREVIEW, previewOf());
  setHeaderRow('8');
  expect(await screen.findByRole('cell', { name: 'Temp (°C)' })).toBeVisible();
  expect(api.lastRequest('delete', job).pathParams.job_id).toBe('previous');
  expect(screen.queryByText('Reading file…')).toBeNull();
});

it('shows the excluded table title and range alongside the selected readings', async () => {
  const { proposal, sheets } = workbookInspection;
  serveInspection(api, {
    ...workbookInspection,
    proposal: { ...proposal, questions: [] },
    sheets: sheets.map((sheet) => ({
      ...sheet,
      tables: sheet.tables.map((table) =>
        table.header_row === 1 ? { ...table, title: 'Setup', timed: false } : table
      ),
    })),
  });
  openWorkbook();
  const tables = within(await screen.findByRole('group', { name: 'Table' }));
  expect(tables.getByRole('radio', { name: /^A8:C48/ })).toBeChecked();
  const setup = tables.getByRole('radio', { name: /Setup.*A1:B6.*Not imported/ });
  api.on('get', INSPECTION, inspectedTable);
  fireEvent.click(setup);
  expect(await screen.findByRole('cell', { name: 'OD600' })).toBeVisible();
});
