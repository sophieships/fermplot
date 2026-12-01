import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  headerRowOutOfRange,
  offlineTableInspection,
  previewOf,
  readmeInspection,
  stagedReceipt,
  workbookInspection,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { answerProfileCommands } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type {
  LayoutQuestion,
  SourceFileInspection,
  TableChoice,
  WorkbookSheet,
} from '@/lib/api/endpoints/source-files';
import { APIError } from '@/lib/api/errors';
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

const STAGED = workbookInspection.id;
const readings = previewOf();
const onUpload = vi.fn();

async function approvedLayout() {
  await waitFor(() => expect(onUpload).toHaveBeenCalledTimes(1));
  return profiles.create.mock.calls[0][0].layout;
}

function inspected(choice: TableChoice) {
  if (choice.headerRow === 99) {
    return Promise.reject(new APIError(422, 'Unprocessable Content', headerRowOutOfRange));
  }
  if (choice.sheet === 'Readme') return Promise.resolve(readmeInspection);
  return Promise.resolve(choice.headerRow === 1 ? offlineTableInspection : workbookInspection);
}

function deferred<T>() {
  let resolve: (value: T) => void = () => {};
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

const approveButton = () => screen.getByRole('button', { name: 'Approve' });

function openReview(inspection?: SourceFileInspection) {
  if (inspection) api.inspect.mockResolvedValueOnce(inspection);
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <LayoutReview
        file={new File(['PK'], 'Run 7.xlsx')}
        timezone="UTC"
        busy={false}
        blockedReason={null}
        onUpload={onUpload}
      />
    </QueryClientProvider>
  );
  fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
}

function setHeaderRow(row: string) {
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Header row' }), {
    target: { value: row },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
}

beforeEach(() => {
  vi.clearAllMocks();
  api.stage.mockResolvedValue(stagedReceipt(STAGED));
  api.inspect.mockImplementation((_id: string, choice: TableChoice) => inspected(choice));
  api.preview.mockResolvedValue(readings);
  answerProfileCommands(profiles);
});

it('names the bound of a header row past the sheet and keeps the table it had', async () => {
  openReview();
  expect(await screen.findByRole('spinbutton', { name: 'Header row' })).toHaveValue(8);

  setHeaderRow('99');

  const alert = await screen.findByRole('alert');
  const message = "Row 99 of sheet 'Vessel 1' is blank or past its last row, 48";
  for (const text of ['Header row out of range', message, '99', '48']) {
    expect(within(alert).getByText(text)).toBeVisible();
  }
  expect(screen.getByRole('cell', { name: 'Temp (°C)' })).toBeVisible();
  expect(api.inspect).toHaveBeenLastCalledWith(
    STAGED,
    { sheet: 'Vessel 1', headerRow: 99 },
    expect.anything()
  );
});

it('drafts from a header row set by hand and approves what it reads', async () => {
  openReview();
  await screen.findByRole('spinbutton', { name: 'Header row' });

  setHeaderRow('1');

  expect(await screen.findByRole('cell', { name: 'OD600' })).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Header row' })).toHaveValue(1);
  const approve = screen.getByRole('button', { name: 'Approve' });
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
  openReview({ ...workbookInspection, sheets: [...workbookInspection.sheets, broken] });

  const sheets = within(await screen.findByRole('group', { name: 'Sheet' }));
  expect(sheets.getByRole('radio', { name: /^Vessel 1\s+Layout 1$/ })).toBeChecked();
  expect(sheets.getByRole('radio', { name: /^Vessel 2\s+Hidden\s+Layout 1$/ })).toBeEnabled();
  expect(sheets.getByRole('radio', { name: /^Readme\s+Unlikely by name$/ })).toBeEnabled();
  const chart = sheets.getByRole('radio', { name: /^Chart1\s+Chart$/ });
  expect(chart).toBeDisabled();
  expect(chart).toHaveAccessibleDescription('A chart sheet holds no cells.');
  const raw = sheets.getByRole('radio', { name: /^Raw\s+Unreadable$/ });
  expect(raw).toBeDisabled();
  expect(raw).toHaveAccessibleDescription('Sheet Raw is unreadable.');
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
  openReview({
    ...workbookInspection,
    proposal: { ...proposal, questions: [...proposal.questions, decimal] },
  });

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

  expect(api.inspect).toHaveBeenCalledTimes(1);
  const profile = await approvedLayout();
  expect(profile.container).toEqual({ kind: 'workbook', sheet: 'Vessel 1', header_rows: 1 });
  expect(profile.header).toEqual({ find: ['Time (h)', 'Temp (°C)', 'pH'] });
});

it('inspects again from another table and drafts from it', async () => {
  openReview();
  const tables = within(await screen.findByRole('group', { name: 'Table' }));

  fireEvent.click(tables.getByRole('radio', { name: /^A1:B6/ }));

  expect(await screen.findByRole('cell', { name: 'OD600' })).toBeVisible();
  expect(api.inspect).toHaveBeenLastCalledWith(
    STAGED,
    { sheet: 'Vessel 1', headerRow: 1 },
    expect.anything()
  );
  expect(screen.getByRole('radio', { name: /^A1:B6/ })).toBeChecked();
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.click(approveButton());
  expect((await approvedLayout()).header).toEqual({ find: ['Time (h)', 'OD600'] });
});

it('shows why a chosen sheet has no table and keeps the other sheets to choose', async () => {
  openReview();
  fireEvent.click(await screen.findByRole('radio', { name: /^Readme/ }));

  const alert = await screen.findByRole('alert');
  expect(within(alert).getByText('This sheet cannot be reviewed')).toBeVisible();
  const message = "Sheet 'Readme' holds no header above rows of readings";
  expect(within(alert).getByText(message)).toBeVisible();
  expect(screen.getByRole('radio', { name: /^Readme/ })).toBeChecked();
  expect(screen.getByRole('spinbutton', { name: 'Header row' })).toHaveValue(null);

  fireEvent.click(screen.getByRole('radio', { name: /^Vessel 1/ }));
  expect(await screen.findByRole('group', { name: 'Table' })).toBeVisible();
  expect(api.inspect).toHaveBeenLastCalledWith(
    STAGED,
    { sheet: 'Vessel 1', headerRow: null },
    expect.anything()
  );
});

it('moves the header row on the sheet being switched to, not the one last read', async () => {
  const switched = deferred<typeof workbookInspection>();
  openReview();
  await screen.findByRole('group', { name: 'Table' });

  api.inspect.mockReturnValueOnce(switched.promise);
  fireEvent.click(screen.getByRole('radio', { name: /^Vessel 2/ }));
  await waitFor(() => expect(screen.getByRole('radio', { name: /^Vessel 2/ })).toBeChecked());
  setHeaderRow('1');

  await waitFor(() =>
    expect(api.inspect).toHaveBeenLastCalledWith(
      STAGED,
      { sheet: 'Vessel 2', headerRow: 1 },
      expect.anything()
    )
  );
  switched.resolve(workbookInspection);
});

it('holds Approve while the readings shown are of another table', async () => {
  const offline = deferred<typeof offlineTableInspection>();
  const offlineReadings = deferred<typeof readings>();
  api.preview.mockImplementation((_id: string, body: { layout_profile: { header: object } }) =>
    JSON.stringify(body.layout_profile.header).includes('OD600')
      ? offlineReadings.promise
      : Promise.resolve(readings)
  );
  openReview();
  fireEvent.click(await screen.findByRole('radio', { name: /^A8:C48/ }));
  await waitFor(() => expect(approveButton()).toBeEnabled());

  api.inspect.mockReturnValueOnce(offline.promise);
  fireEvent.click(screen.getByRole('radio', { name: /^A1:B6/ }));
  await waitFor(() =>
    expect(approveButton()).toHaveAccessibleDescription('Reading the chosen table…')
  );
  expect(screen.getByRole('region', { name: 'Readings' })).toHaveAttribute('aria-busy', 'true');

  offline.resolve(offlineTableInspection);
  expect(await screen.findByRole('cell', { name: 'OD600' })).toBeVisible();
  expect(approveButton()).toHaveAccessibleDescription('Reading the file under these answers…');
  fireEvent.click(approveButton());
  expect(profiles.create).not.toHaveBeenCalled();

  offlineReadings.resolve(readings);
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.click(approveButton());
  expect((await approvedLayout()).header).toEqual({ find: ['Time (h)', 'OD600'] });
});

it('counts a two-row header from its first row, not as preamble', async () => {
  const { container } = workbookInspection;
  openReview({ ...workbookInspection, container: { ...container, header_rows: 2 }, header_row: 7 });

  expect(await screen.findByRole('rowheader', { name: '1–6' })).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Header row' })).toHaveValue(7);
});

it('shows an unrecognized sheet type as unavailable and describes an unrecognized sheet status', async () => {
  const sheets = structuredClone(workbookInspection.sheets);
  Reflect.set(sheets[0], 'kind', 'macro');
  Reflect.set(sheets[1], 'unlikely', '__proto__');

  openReview({ ...workbookInspection, sheets });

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
    api.inspect.mockImplementation((_id: string, choice: TableChoice) =>
      choice.sheet === 'Vessel 2' ? Promise.resolve(unfamiliar) : inspected(choice)
    );
    openReview();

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
    expect(api.preview).not.toHaveBeenCalled();
    expect(profiles.create).not.toHaveBeenCalled();
    expect(onUpload).not.toHaveBeenCalled();
  }
);
