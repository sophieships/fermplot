import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { ingestionJob, ingestionResult } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import {
  inspectionOf,
  previewAccounting,
  previewOf,
  stagedReceipt,
  workbookInspection,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  answerProfileCommands,
  PREVIEW_DIGEST,
  PROFILE_ID,
  profileMatch,
  REVISION_ID,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceFileInspection } from '@/lib/api/endpoints/source-files';
import { plainUploadAccepted as accepted } from '../../__tests__/upload-fixtures';
import FileUpload from '../file-upload';

const STAGED = 'ffffffff-ffff-4fff-8fff-ffffffffffff';

const getTimezone = vi.hoisted(() => vi.fn());
const readJob = vi.hoisted(() => vi.fn());
const plainUpload = vi.hoisted(() => vi.fn());
const sourceFiles = vi.hoisted(() => ({
  stage: vi.fn(),
  inspect: vi.fn(),
  preview: vi.fn(),
  count: vi.fn(),
}));
const profiles = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  propose: vi.fn(),
  approve: vi.fn(),
  revision: vi.fn(),
}));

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
    ({ ingestionsAPI: { get: readJob } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({ uploadAPI: { inferFileKind: vi.fn(), plain: plainUpload } }) satisfies ApiModuleMock<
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
vi.mock(
  '@/lib/api/endpoints/source-profiles',
  () =>
    ({ sourceProfilesAPI: profiles }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-profiles')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

function inspection(overrides: Partial<SourceFileInspection>) {
  return inspectionOf({
    container: { kind: 'delimited', encoding: 'utf-8', delimiter: 'tab' },
    header_row: 1,
    sheets: [],
    groups: [],
    sample: [{ row: 1, cells: ['Time (min)'] }],
    proposal: { evidence: {}, fields: {}, questions: [] },
    channels: [],
    refusal: null,
    matches: [],
    ...overrides,
  });
}

async function reviewLayout(filename = 'export.txt') {
  const client = createTestQueryClient();
  await renderAt(
    '/',
    <QueryClientProvider client={client}>
      <FileUpload scopeKey="user:workspace" />
    </QueryClientProvider>
  );
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, {
    target: { files: [new File(['a,b\n1,2'], filename, { type: 'text/plain' })] },
  });
  await act(async () => {});
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
  });
  await act(async () => vi.advanceTimersByTimeAsync(10));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  getTimezone.mockResolvedValue({ timezone: 'UTC' });
  readJob.mockResolvedValue({
    id: accepted.job_id,
    data_source_id: accepted.data_source_id,
    run_id: accepted.run_id,
    status: 'pending',
    current_step: 'queued',
    step_details: {},
    retry_allowed: false,
    job_attempt: 0,
    created_at: '2026-11-19T12:00:00Z',
    updated_at: '2026-11-19T12:00:00Z',
  });
  sourceFiles.stage.mockResolvedValue(stagedReceipt(STAGED));
  sourceFiles.count.mockResolvedValue({ count: 2 });
});

afterEach(() => {
  vi.useRealTimers();
});

it.each([true, false])(
  'shows a single file-specific time note only for close Excel dates (close = %s)',
  async (close) => {
    const match = profileMatch('exact');
    const filename = 'readings.xlsx';
    const excel_time_rows: [number, number] | null = close ? [2, 3] : null;
    sourceFiles.inspect.mockResolvedValue({ ...workbookInspection, matches: [match] });
    answerProfileCommands(profiles, { target: 'timeseries' });
    sourceFiles.preview.mockResolvedValue(
      previewOf({ accounting: previewAccounting({ excel_time_rows }) })
    );
    plainUpload.mockResolvedValue({ ...accepted, filename, source_profile: match.profile });
    readJob.mockResolvedValue(
      ingestionJob({ status: 'completed', result: ingestionResult({ filename, excel_time_rows }) })
    );

    await reviewLayout(filename);
    expect(screen.getByRole('region', { name: 'Readings' })).toBeVisible();
    const note = /less than 1 millisecond apart/;
    expect(screen.queryAllByText(note)).toHaveLength(close ? 1 : 0);
    if (close) expect(screen.getByText(note)).toHaveTextContent('Rows 2 and 3');
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    });
    await act(async () => vi.advanceTimersByTimeAsync(1000));

    expect(screen.getByText('Ingestion complete')).toBeVisible();
    expect(screen.queryAllByText(note)).toHaveLength(close ? 1 : 0);
    if (close) {
      expect(screen.getByText(note)).toHaveTextContent('Rows 2 and 3 in readings.xlsx');
      expect(screen.getByText(note)).toHaveTextContent('CSV or ISO-8601 text');
    }
  }
);

it('queues a staged file under the profile it matches exactly and names it', async () => {
  const match = profileMatch('exact');
  sourceFiles.inspect.mockResolvedValue(inspection({ matches: [match] }));
  answerProfileCommands(profiles, { target: 'samples' });
  sourceFiles.preview.mockResolvedValue(previewOf({ accounting: previewAccounting() }));
  plainUpload.mockResolvedValue({ ...accepted, source_profile: match.profile });
  await reviewLayout();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  });

  const formData = plainUpload.mock.calls[0][0] as FormData;
  expect(formData.get('staged_file_id')).toBe(STAGED);
  expect(formData.get('source_profile_revision_id')).toBe(match.profile.revision.id);
  expect(formData.get('file_kind')).toBe('assay');

  expect(screen.getByText('Upload queued')).toBeInTheDocument();
  expect(screen.getByText('Profile Bioreactor export, revision 1')).toBeInTheDocument();
  const { id, revision: read } = match.profile;
  expect(screen.getByRole('link', { name: 'Batch ingest' })).toHaveAttribute(
    'href',
    `/data-library/source-profiles/${id}/batch?revision=${read.id}`
  );
});

it('says how many staged files a profile approved here reads and links their batch', async () => {
  sourceFiles.inspect.mockResolvedValue(
    inspection({
      container: { kind: 'delimited', encoding: 'utf-8', delimiter: 'semicolon' },
      sample: [
        { row: 1, cells: ['Timestamp', 'pH'] },
        { row: 2, cells: ['01.11.2026 13:00:00', '7,01'] },
      ],
      proposal: {
        evidence: {},
        fields: {
          grammar_version: 1,
          'container.kind': 'delimited',
          'container.delimiter': 'semicolon',
          'header.find': ['Timestamp', 'pH'],
          'number.decimal': ',',
          'columns.0': { role: 'time', time: { kind: 'timestamp', format: 'dd.mm.yyyy hh:mm:ss' } },
          'columns.1': { role: 'value', time_column: 0 },
        },
        questions: [],
      },
    })
  );
  sourceFiles.preview.mockResolvedValue(
    previewOf({ accounting: previewAccounting({ rows_read: 1 }), preview_digest: PREVIEW_DIGEST })
  );
  answerProfileCommands(profiles);
  const approved = {
    id: PROFILE_ID,
    name: 'export',
    revision: { id: REVISION_ID, revision_number: 1 },
  };
  plainUpload.mockResolvedValue({ ...accepted, source_profile: approved });
  await reviewLayout();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  });
  await act(async () => vi.advanceTimersByTimeAsync(10));

  expect(profiles.approve).toHaveBeenCalledWith(
    PROFILE_ID,
    REVISION_ID,
    { preview_digest: PREVIEW_DIGEST, source_file_id: STAGED },
    expect.any(String)
  );
  expect(sourceFiles.count).toHaveBeenCalledWith(
    { source_profile_revision_id: REVISION_ID },
    expect.anything()
  );
  expect(screen.getByText('Upload queued')).toBeInTheDocument();
  expect(screen.getByText('· 2 staged files match')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Batch ingest' })).toHaveAttribute(
    'href',
    `/data-library/source-profiles/${PROFILE_ID}/batch?revision=${REVISION_ID}`
  );
});
