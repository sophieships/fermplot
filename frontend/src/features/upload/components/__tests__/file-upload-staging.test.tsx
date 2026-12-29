import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { sessionStore } from '@/__tests__/session-storage';
import { TestAuthProvider } from '@/__tests__/test-app';
import {
  seriesListing,
  splitOutcome,
  splitReceipt,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { APIError } from '@/lib/api/errors';
import FileUpload from '../file-upload';
import { DAY_FIRST, readings, STAGED, semicolon } from './layout-review-fixtures';

const inferFileKind = vi.hoisted(() => vi.fn());
const sourceFiles = vi.hoisted(() => ({
  stage: vi.fn(),
  get: vi.fn(),
  inspect: vi.fn(),
  preview: vi.fn(),
  series: vi.fn(),
  split: vi.fn(),
  readSplit: vi.fn(),
}));
const getTimezone = vi.hoisted(() => vi.fn());
const scope = vi.hoisted(() => ({ key: 'user:workspace' }));
let tab: Map<string, string>;

vi.mock(
  '@/lib/api/client',
  () =>
    ({ apiClient: { get: getTimezone, post: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/client')
    >
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({ uploadAPI: { inferFileKind, plain: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/upload')
    >
);
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: sourceFiles }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
const signedInAs = () => ({ scopeKey: scope.key });

function select(...files: File[]) {
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, { target: { files } });
}

function file(name = 'plate.csv', bytes = 'a,b\n1,2', lastModified = 1234) {
  return new File([bytes], name, { type: 'text/csv', lastModified });
}

function choose(...names: string[]) {
  select(...names.map((name) => file(name)));
}

function renderUpload() {
  const client = createTestQueryClient();
  render(
    <QueryClientProvider client={client}>
      <TestAuthProvider auth={signedInAs}>
        <FileUpload scopeKey="user:workspace" />
      </TestAuthProvider>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  tab = sessionStore();
  scope.key = 'user:workspace';
  getTimezone.mockResolvedValue({ timezone: 'UTC' });
  inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
  sourceFiles.stage.mockImplementation((_file, key) => ({
    ...stagedReceipt(),
    idempotency_key: key,
  }));
});

it('stages several selected files at once and keeps the single-file upload', async () => {
  renderUpload();
  choose('one.csv');
  expect(await screen.findByRole('button', { name: 'Upload' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Stage / })).toBeNull();
  choose('two.csv', 'three.csv');
  fireEvent.click(await screen.findByRole('button', { name: 'Stage 3 files' }));

  await waitFor(() => expect(screen.getByText('3 of 3 staged')).toBeInTheDocument());
  expect(sourceFiles.stage.mock.calls.map(([file]) => (file as File).name)).toEqual([
    'one.csv',
    'two.csv',
    'three.csv',
  ]);
  expect(screen.getByRole('button', { name: 'Upload' })).toBeInTheDocument();
});

it('keeps a staged file staged when the selection goes down to one file and back', async () => {
  renderUpload();
  choose('a.csv', 'b.csv');
  fireEvent.click(await screen.findByRole('button', { name: 'Stage 2 files' }));
  await screen.findByText('2 of 2 staged');
  fireEvent.click(screen.getByRole('button', { name: 'Remove a.csv' }));
  choose('c.csv');
  fireEvent.click(await screen.findByRole('button', { name: 'Stage 2 files' }));

  await screen.findByText('2 of 2 staged');
  expect(sourceFiles.stage.mock.calls.map(([file]) => (file as File).name)).toEqual([
    'a.csv',
    'b.csv',
    'c.csv',
  ]);
});

const original = { id: '22222222-2222-4222-8222-222222222222', name: 'Original plate.csv' };

async function openLayout(selected: File) {
  inferFileKind.mockResolvedValue({ file_kind: null });
  const view = await renderAt(
    '/',
    <QueryClientProvider client={createTestQueryClient()}>
      <TestAuthProvider auth={signedInAs}>
        <FileUpload scopeKey={scope.key} />
      </TestAuthProvider>
    </QueryClientProvider>,
    { auth: signedInAs }
  );
  await act(async () => select(selected));
  const review = await screen.findByRole('button', { name: 'Review layout' });
  await act(async () => fireEvent.click(review));
  return view;
}

function mockSplitLayout() {
  sourceFiles.inspect.mockResolvedValue({
    ...semicolon,
    proposal: {
      ...semicolon.proposal,
      fields: {
        ...semicolon.proposal.fields,
        'header.find': ['Timestamp', 'pH', 'Vessel'],
        'columns.0': DAY_FIRST,
        'columns.2': { role: 'series_key' },
        series: { select: 'B1' },
        target: 'timeseries',
      },
      questions: [],
    },
  });
  sourceFiles.preview.mockResolvedValue(readings);
  sourceFiles.series.mockResolvedValue(seriesListing(['B1']));
  sourceFiles.get.mockResolvedValue({ duplicate: null, ingested_source: null });
}

it('replays staging and the held split when the same file is selected on a reopened upload page', async () => {
  mockSplitLayout();
  const stagedByKey = new Map<string, string>();
  sourceFiles.stage.mockImplementation((_file, key: string) => {
    const id = stagedByKey.get(key) ?? (stagedByKey.size === 0 ? STAGED : 'different-staged-id');
    stagedByKey.set(key, id);
    return { ...stagedReceipt(id), idempotency_key: key };
  });
  sourceFiles.split
    .mockRejectedValueOnce(new Error('Response lost'))
    .mockResolvedValue(splitReceipt);
  sourceFiles.readSplit.mockResolvedValue(splitOutcome(['B1'], {}));

  const first = await openLayout(file());
  fireEvent.click(await screen.findByRole('button', { name: 'Split into runs' }));
  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Split into 1 run' }));
  await screen.findByText(/The result could not be confirmed/);
  expect(sourceFiles.split.mock.calls[0][1]).toMatchObject({
    timezone: 'UTC',
    rows: [{ series: 'B1', new_run_name: 'plate B1' }],
  });
  expect(tab.size).toBe(2);
  first.unmount();
  sourceFiles.inspect.mockRejectedValue(new Error('The split consumed the staged file'));

  await openLayout(file());
  expect(sourceFiles.stage.mock.calls[1][1]).toBe(sourceFiles.stage.mock.calls[0][1]);
  expect(await screen.findByRole('link', { name: 'plate B1' })).toBeVisible();
  expect(sourceFiles.split.mock.calls[0][0]).toBe(STAGED);
  expect(sourceFiles.split.mock.calls).toEqual([
    sourceFiles.split.mock.calls[0],
    sourceFiles.split.mock.calls[0],
  ]);
  expect(sourceFiles.inspect).toHaveBeenCalledTimes(1);
  expect(tab.size).toBe(0);
});

it.each([
  ['name', 'another.csv', 'a,b\n1,2', 1234, 'user:workspace'],
  ['size', 'plate.csv', 'a,b\n1,200', 1234, 'user:workspace'],
  ['last-modified time', 'plate.csv', 'a,b\n1,2', 5678, 'user:workspace'],
  ['workspace', 'plate.csv', 'a,b\n1,2', 1234, 'user:another-workspace'],
])('uses a fresh staging key when the %s changes', async (_field, name, bytes, time, workspace) => {
  sourceFiles.stage.mockRejectedValue(new Error('Response lost'));
  const first = await openLayout(file());
  await screen.findByText(/The result could not be confirmed/);
  first.unmount();

  scope.key = workspace;
  await openLayout(file(name, bytes, time));
  await screen.findByText(/The result could not be confirmed/);
  expect(sourceFiles.stage.mock.calls[1][1]).not.toBe(sourceFiles.stage.mock.calls[0][1]);
});

it('clears an uncertain staging hold after its receipt is recovered', async () => {
  mockSplitLayout();
  sourceFiles.stage.mockRejectedValueOnce(new Error('Response lost'));
  const first = await openLayout(file());
  await screen.findByText(/The result could not be confirmed/);
  expect(tab.size).toBe(1);
  first.unmount();

  await openLayout(file());
  await screen.findByRole('heading', { name: 'Review the layout' });
  expect(sourceFiles.stage.mock.calls[1][1]).toBe(sourceFiles.stage.mock.calls[0][1]);
  expect(tab.size).toBe(0);
});

it('shows the original source and disables a new split of its staged duplicate', async () => {
  mockSplitLayout();
  sourceFiles.get.mockResolvedValue({
    duplicate: 'ingested',
    ingested_source: { id: original.id, name: original.name, run_id: STAGED },
  });
  await openLayout(file());
  const split = await screen.findByRole('button', { name: 'Split into runs' });
  await act(async () => fireEvent.click(split));

  expect(await screen.findByText(/This file matches an ingested source/)).toBeVisible();
  expect(screen.getByRole('link', { name: original.name })).toHaveAttribute(
    'href',
    `/runs/${STAGED}?tab=mappings#data-source-${original.id}`
  );
  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  const submit = screen.getByRole('button', { name: 'Split into 1 run' });
  expect(submit).toBeDisabled();
  expect(submit).toHaveAccessibleDescription(
    /This file matches an ingested source Original plate\.csv/
  );
  expect(sourceFiles.split).not.toHaveBeenCalled();
});

it('shows the source and its run link when the server refuses a split from a stale page', async () => {
  mockSplitLayout();
  sourceFiles.split.mockRejectedValue(
    new APIError(409, 'Conflict', {
      detail: {
        code: 'source_file_duplicate',
        ingested_source: { ...original, run_id: STAGED },
      },
    })
  );
  await openLayout(file());
  const split = await screen.findByRole('button', { name: 'Split into runs' });
  await act(async () => fireEvent.click(split));
  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Split into 1 run' }));

  const refusal = within(await screen.findByRole('alert'));
  expect(refusal.getByText(/This file matches an ingested source/)).toBeVisible();
  expect(refusal.getByRole('link', { name: original.name })).toHaveAttribute(
    'href',
    `/runs/${STAGED}?tab=mappings#data-source-${original.id}`
  );
});
