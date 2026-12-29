import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { STAGED_ID, stagedReceipt } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { APIError } from '@/lib/api/errors';
import FileUpload from '../file-upload';

const getTimezone = vi.hoisted(() => vi.fn());
const inferFileKind = vi.hoisted(() => vi.fn());
const limits = vi.hoisted(() => vi.fn());
const plainUpload = vi.hoisted(() => vi.fn());
const stage = vi.hoisted(() => vi.fn());
const assayReaderKeys = vi.hoisted(() => vi.fn());
const listRuns = vi.hoisted(() => vi.fn());
const listMetrics = vi.hoisted(() => vi.fn());

vi.mock(
  '@/lib/api/client',
  () =>
    ({ apiClient: { get: getTimezone, post: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/client')
    >
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({ uploadAPI: { inferFileKind, limits, plain: plainUpload } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/upload')
    >
);
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({
      sourceFilesAPI: { stage, assayReaderKeys, inspect: vi.fn(), preview: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/source-files')>
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { list: listRuns } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: listMetrics } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);

const RUN_ID = '44444444-4444-4444-8444-444444444444';
const CEDEX_KEYS = [
  { key: 'GLU2B', unit: 'g/L' },
  { key: 'LAC2B', unit: 'g/L' },
  { key: 'NH3B', unit: null },
];

async function settle(): Promise<void> {
  await act(async () => {});
}

async function choose(name: string): Promise<void> {
  render(<FileUpload scopeKey="user:workspace" />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={createTestQueryClient()}>
        <TestAuthProvider auth={{ scopeKey: 'user:workspace' }}>{children}</TestAuthProvider>
      </QueryClientProvider>
    ),
  });
  await settle();
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [new File(['report'], name)] } });
  for (let round = 0; round < 3; round += 1) await settle();
}

async function readWith(reader: string): Promise<void> {
  fireEvent.change(screen.getByRole('combobox', { name: 'Read file as' }), {
    target: { value: reader },
  });
  await waitFor(() => expect(assayReaderKeys).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByText('Reading the file…')).toBeNull());
}

async function pickMetric(key: string, metric: string): Promise<void> {
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: `Metric for ${key}` }));
  await user.click(await screen.findByRole('option', { name: new RegExp(metric) }));
}

function notRead(key: string): void {
  fireEvent.click(screen.getByRole('checkbox', { name: `${key} not read` }));
}

const uploadButton = () => screen.getByRole('button', { name: 'Upload' });

function sent(): FormData {
  return plainUpload.mock.calls[0][0] as FormData;
}

beforeEach(() => {
  vi.clearAllMocks();
  getTimezone.mockResolvedValue({ timezone: 'Europe/Paris' });
  inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
  limits.mockResolvedValue({
    accepted_extensions: ['.csv'],
    specified_schema_extensions: ['.csv', '.xlsx'],
    accepted_media_types: ['text/csv'],
    assay_readers: [
      { reader: 'cedex_bio_ht', extensions: ['.txt'] },
      { reader: 'vi_cell_xr', extensions: ['.txt'] },
      { reader: 'nucleoview', extensions: ['.csv'] },
    ],
    layout_profile_extensions: ['.csv', '.tsv', '.txt', '.xlsx'],
    layout_profile_max_bytes: 1024,
    layout_profile_media_types: [],
    max_file_size_bytes: 50 * 1024 * 1024,
    station_extensions: ['.zip'],
  });
  stage.mockResolvedValue(stagedReceipt());
  assayReaderKeys.mockResolvedValue({
    schema_version: 1,
    id: STAGED_ID,
    reader: 'cedex_bio_ht',
    keys: CEDEX_KEYS,
  });
  listRuns.mockResolvedValue({
    runs: [{ id: RUN_ID, name: 'B01 fed-batch' }],
    total: 1,
    limit: 200,
    offset: 0,
  });
  listMetrics.mockResolvedValue({
    metrics: [metricFixture('glucose', 'Glucose'), metricFixture('lactate', 'Lactate')],
    total: 2,
  });
  plainUpload.mockReturnValue(new Promise(() => undefined));
});

it('offers the two text readers for a .txt and preselects neither', async () => {
  await choose('report.txt');

  const readAs = screen.getByRole('combobox', { name: 'Read file as' });
  expect(readAs).toHaveDisplayValue('Choose how to read this file');
  expect(screen.getByRole('option', { name: 'Cedex Bio HT export' })).toBeEnabled();
  expect(screen.getByRole('option', { name: 'Vi-CELL XR report' })).toBeEnabled();
  expect(screen.getByRole('option', { name: 'Another layout, reviewed' })).toBeEnabled();
  expect(screen.queryByRole('option', { name: 'Specified schema' })).toBeNull();
  expect(screen.getByRole('option', { name: 'Time-series measurements' })).toBeDisabled();
  expect(screen.queryByRole('option', { name: 'NucleoView NC-200 report' })).toBeNull();
  expect(inferFileKind).not.toHaveBeenCalled();
  expect(stage).not.toHaveBeenCalled();
});

it('adds NucleoView for a .csv and keeps the header inference', async () => {
  await choose('counts.csv');

  expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
    'Time-series measurements'
  );
  expect(screen.getByRole('option', { name: 'NucleoView NC-200 report' })).toBeEnabled();
  expect(screen.queryByRole('option', { name: 'Cedex Bio HT export' })).toBeNull();
  expect(inferFileKind).toHaveBeenCalledTimes(1);
});

it('stages the file once and lists the keys the reader finds with their units', async () => {
  await choose('report.txt');
  await readWith('cedex_bio_ht');

  expect(stage).toHaveBeenCalledTimes(1);
  expect(assayReaderKeys).toHaveBeenCalledWith(STAGED_ID, 'cedex_bio_ht', expect.anything());
  const rows = screen.getAllByRole('row').slice(1);
  expect(rows.map((row) => within(row).getAllByRole('cell')[0].textContent)).toEqual([
    'GLU2B',
    'LAC2B',
    'NH3B',
  ]);
  expect(within(rows[0]).getByText('g/L')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Metric for NH3B' })).toBeInTheDocument();
});

it('holds the upload until every key has a choice and one maps to a metric', async () => {
  await choose('report.txt');
  await readWith('cedex_bio_ht');

  expect(uploadButton()).toBeDisabled();
  expect(screen.getByText('Choose a metric or Not read for every key.')).toBeInTheDocument();
  notRead('GLU2B');
  notRead('LAC2B');
  notRead('NH3B');
  expect(uploadButton()).toBeDisabled();
  expect(screen.getByText('Map at least one key to a metric.')).toBeInTheDocument();

  await pickMetric('GLU2B', 'Glucose');

  expect(screen.getByRole('checkbox', { name: 'GLU2B not read' })).not.toBeChecked();
  expect(uploadButton()).toBeEnabled();
});

it('sends each key mapped to its metric code or null under the staged file', async () => {
  await choose('report.txt');
  await readWith('cedex_bio_ht');
  await pickMetric('GLU2B', 'Glucose');
  await pickMetric('LAC2B', 'Lactate');
  notRead('NH3B');
  fireEvent.click(uploadButton());
  await settle();

  expect(sent().get('file')).toBeNull();
  expect(sent().get('staged_file_id')).toBe(STAGED_ID);
  expect(sent().get('file_kind')).toBe('assay');
  expect(sent().get('timezone')).toBe('Europe/Paris');
  expect(sent().get('run_id')).toBeNull();
  expect(JSON.parse(sent().get('assay_reader') as string)).toEqual({
    reader: 'cedex_bio_ht',
    analytes: { GLU2B: 'glucose', LAC2B: 'lactate', NH3B: null },
  });
});

it('adds the results to the chosen run', async () => {
  await choose('report.txt');
  await readWith('cedex_bio_ht');
  await pickMetric('GLU2B', 'Glucose');
  notRead('LAC2B');
  notRead('NH3B');
  fireEvent.change(screen.getByRole('combobox', { name: 'Add to run' }), {
    target: { value: RUN_ID },
  });
  fireEvent.click(uploadButton());
  await settle();

  expect(sent().get('run_id')).toBe(RUN_ID);
  expect(sent().get('staged_file_id')).toBe(STAGED_ID);
});

it('shows why the key read failed and reads again on retry', async () => {
  assayReaderKeys.mockRejectedValueOnce(new Error('Key read unavailable'));
  await choose('report.txt');
  await readWith('vi_cell_xr');

  expect(screen.getByText('Key read unavailable')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('table')).toBeInTheDocument();
});

it('renders a refusal of the key read with its message and line', async () => {
  assayReaderKeys.mockRejectedValue(
    new APIError(422, 'Unprocessable Entity', {
      detail: {
        code: 'report_format_unknown',
        message: "line 'Cell count' is not a Vi-CELL XR report line",
        row: 4,
        row_index: 3,
        column: 'A',
        column_position: 0,
        field: 'key',
        value: 'Cell count',
        rule: 'report_line',
      },
    })
  );
  await choose('report.txt');
  await readWith('vi_cell_xr');

  expect(
    screen.getByText("line 'Cell count' is not a Vi-CELL XR report line (line 4).")
  ).toBeInTheDocument();
  expect(screen.queryByRole('table')).toBeNull();
  expect(uploadButton()).toBeDisabled();
});
