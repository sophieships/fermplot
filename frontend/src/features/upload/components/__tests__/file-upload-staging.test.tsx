import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import FileUpload from '../file-upload';

const inferFileKind = vi.hoisted(() => vi.fn());
const sourceFiles = vi.hoisted(() => ({ stage: vi.fn(), inspect: vi.fn(), preview: vi.fn() }));
const getTimezone = vi.hoisted(() => vi.fn());

vi.mock(
  '@/lib/api',
  () =>
    ({ apiClient: { get: getTimezone, post: vi.fn(), upload: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api')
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
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

function choose(...names: string[]) {
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, {
    target: { files: names.map((name) => new File(['a,b\n1,2'], name, { type: 'text/csv' })) },
  });
}

function renderUpload() {
  const client = createTestQueryClient();
  render(
    <QueryClientProvider client={client}>
      <FileUpload scopeKey="user:workspace" />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  getTimezone.mockResolvedValue({ timezone: 'UTC' });
  inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
  sourceFiles.stage.mockResolvedValue({ result: { kind: 'staged_source_file', id: 'x' } });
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
