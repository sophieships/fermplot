import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { sessionStore } from '@/__tests__/session-storage';
import type { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError, NetworkError } from '@/lib/api/errors';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import BatchView from '../batch-view';
import {
  approvedRevision,
  BATCH,
  batchFile,
  batchRead,
  ELAPSED,
  fileId,
  fillTemplate,
  ingestButton,
  PROFILE,
  profileRead,
  RECEIPT,
  REVISION,
  RUN,
  run,
  staged,
} from './batch-fixtures';

const files = vi.hoisted(() => ({
  list: vi.fn(),
  planBatch: vi.fn(),
  ingestBatch: vi.fn(),
  readBatch: vi.fn(),
}));
const profiles = vi.hoisted(() => ({ get: vi.fn(), revision: vi.fn() }));
const runs = vi.hoisted(() => ({ list: vi.fn<typeof runsAPI.list>() }));
const experiments = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn() }));
const design = vi.hoisted(() => ({ units: vi.fn() }));
const download = vi.hoisted(() => vi.fn());
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: files }) satisfies ApiModuleMock<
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
vi.mock(
  '@/lib/api/endpoints/runs',
  () => ({ runsAPI: runs }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: experiments }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({ experimentDesignAPI: design }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiment-design')
    >
);
vi.mock('@/lib/download', () => ({ downloadFile: download }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null, isSwitching: false }),
}));

const STUDY = '55555555-5555-4555-8555-555555555555';
const UNIT = '66666666-6666-4666-8666-666666666666';
const STUDY_TAG = `"experiment:${STUDY}:3"`;
const CLOCK: LayoutFields = {
  columns: [{ role: 'time', time: { kind: 'timestamp', format: 'iso8601' } }],
};

function open(
  names: string[],
  {
    layout = ELAPSED,
    batchId = null as string | null,
    page = staged(names, ['done.csv']),
    revision = approvedRevision(layout),
  } = {}
) {
  profiles.revision.mockResolvedValue(revision);
  files.list.mockResolvedValue(page);
  const batch = batchId ? `&batch=${batchId}` : '';
  return renderAt(
    `/data-library/source-profiles/${PROFILE}/batch?revision=${REVISION}${batch}`,
    <QueryClientProvider client={createTestQueryClient()}>
      <BatchView profileId={PROFILE} revisionId={REVISION} batchId={batchId} />
    </QueryClientProvider>
  );
}

const destination = (name: string) =>
  screen.getByRole('combobox', { name: `Destination of ${name}` });
const runName = (name: string) => screen.getByRole('textbox', { name: `Run name of ${name}` });

beforeEach(() => {
  sessionStore();
  vi.clearAllMocks();
  profiles.get.mockResolvedValue(profileRead());
  runs.list.mockResolvedValue({
    runs: [run(RUN, 'F1'), run(fileId(90), 'F3'), run(fileId(91), 'F3')],
    total: 3,
    limit: 200,
    offset: 0,
  });
  files.ingestBatch.mockResolvedValue(batchRead());
  files.readBatch.mockResolvedValue(batchRead());
  const study = {
    id: STUDY,
    name: 'Feed screen',
    status: 'planned',
    editable: true,
    record_revision: '3',
    planned_unit_count: 1,
    bound_unit_count: 0,
  };
  experiments.list.mockResolvedValue({ experiments: [study], total: 1, limit: 200, offset: 0 });
  experiments.get.mockResolvedValue(study);
  design.units.mockResolvedValue({
    data: {
      units: [
        {
          id: UNIT,
          label: 'Vessel B',
          position: 1,
          sample_role: 'treatment',
          design_role: 'factorial',
          replicate_kind: 'independent',
          block_label: null,
          replicate_group: null,
          placement: null,
          note: null,
          current_run_id: null,
          retired_at: null,
        },
      ],
      total: 1,
      limit: 20,
      offset: 0,
    },
    etag: STUDY_TAG,
  });
});

describe('BatchView planning', () => {
  it('fills each row from the template and leaves names it cannot settle empty', async () => {
    await open(['F1_a.csv', 'F2_b.csv', 'F3_c.csv', 'notes.csv', 'done.csv']);
    await fillTemplate('{run}_{skip}.csv');

    await waitFor(() => expect(destination('F1_a.csv')).toHaveValue('run'));
    expect(within(destination('F1_a.csv').closest('tr')!).getByText('F1')).toBeVisible();
    expect(destination('F2_b.csv')).toHaveValue('new');
    expect(runName('F2_b.csv')).toHaveValue('F2');
    expect(destination('F3_c.csv')).toHaveValue('none');
    expect(destination('notes.csv')).toHaveValue('none');
    expect(screen.getByText('Skipped: Already ingested')).toBeVisible();
    expect(screen.queryByRole('combobox', { name: 'Destination of done.csv' })).toBeNull();
    expect(ingestButton()).toBeDisabled();
    expect(ingestButton()).toHaveAccessibleDescription('2 files need a destination.');
    expect(window.localStorage.setItem).toHaveBeenCalledWith(
      expect.stringContaining(`batch-template.${PROFILE}`),
      '{run}_{skip}.csv'
    );
  });

  it('fills the rows a CSV names, as the template would, and leaves the rest', async () => {
    await open(['F1_a.csv', 'F2_b.csv', 'other.csv']);
    const csv = new File(['file name,run\nF1_a.csv,F1\nF2_b.csv,Fresh run\n'], 'map.csv', {
      type: 'text/csv',
    });
    fireEvent.change(await screen.findByLabelText('Fill from CSV'), { target: { files: [csv] } });

    await waitFor(() => expect(destination('F1_a.csv')).toHaveValue('run'));
    expect(destination('F2_b.csv')).toHaveValue('new');
    expect(runName('F2_b.csv')).toHaveValue('Fresh run');
    expect(destination('other.csv')).toHaveValue('none');
  });

  it('says why a CSV cannot fill', async () => {
    await open(['F1_a.csv']);
    const csv = new File(['file name,run\nF1_a.csv,\n'], 'map.csv', { type: 'text/csv' });
    fireEvent.change(await screen.findByLabelText('Fill from CSV'), { target: { files: [csv] } });
    expect(await screen.findByText('Row 2 of the CSV needs a file name and a run.')).toBeVisible();
  });

  it('says why a template cannot fill', async () => {
    await open(['F1_a.csv']);
    await fillTemplate('{vessel}.csv');
    expect(await screen.findByText('{vessel} is not a placeholder.')).toBeVisible();
    expect(runs.list).not.toHaveBeenCalled();
  });

  it('holds ingest while two files name the same new run', async () => {
    await open(['a.csv', 'b.csv']);
    fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of a.csv' }), {
      target: { value: 'new' },
    });
    fireEvent.change(destination('b.csv'), { target: { value: 'new' } });
    fireEvent.change(runName('b.csv'), { target: { value: 'a' } });

    expect(destination('a.csv')).toHaveAccessibleDescription('Another row names this new run.');
    expect(destination('b.csv')).toHaveAccessibleDescription('Another row names this new run.');
    expect(ingestButton()).toBeDisabled();
    expect(ingestButton()).toHaveAccessibleDescription('2 files share a new run name.');
    expect(files.planBatch).not.toHaveBeenCalled();
  });

  it('marks the rows a refused plan names', async () => {
    files.planBatch.mockRejectedValue(
      new APIError(422, 'Unprocessable Content', {
        detail: {
          code: 'source_file_batch_invalid',
          errors: [{ pointer: '/rows/1', code: 'run_name_taken', source_file_id: fileId(1) }],
          error_total: 1,
        },
      })
    );
    await open(['F1_a.csv', 'F2_b.csv']);
    await fillTemplate('{run}_{skip}.csv');
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    fireEvent.click(ingestButton());

    expect(
      await screen.findByText('The marked rows were refused. Nothing was ingested.')
    ).toBeVisible();
    expect(destination('F2_b.csv')).toHaveAccessibleDescription('A run already has this name.');
    expect(destination('F1_a.csv')).toHaveAccessibleDescription('');
    expect(ingestButton()).toHaveAccessibleDescription('Fix the marked rows.');
    fireEvent.change(runName('F2_b.csv'), { target: { value: 'F2 again' } });
    expect(destination('F2_b.csv')).toHaveAccessibleDescription('');
    expect(ingestButton()).toBeEnabled();
  });

  it('asks for a zone only when the layout has clock times, with an override per file', async () => {
    files.planBatch.mockResolvedValue(RECEIPT);
    await open(['F1_a.csv', 'F2_b.csv'], { layout: CLOCK });
    expect(await screen.findByRole('combobox', { name: 'Timezone' })).toHaveValue('Europe/Berlin');
    await fillTemplate('{run}_{skip}.csv');
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    fireEvent.change(screen.getByRole('combobox', { name: 'Timezone of F2_b.csv' }), {
      target: { value: 'Asia/Tokyo' },
    });
    fireEvent.click(ingestButton());

    await waitFor(() => expect(files.planBatch).toHaveBeenCalled());
    expect(files.planBatch.mock.calls[0][0].rows).toEqual([
      { source_file_id: fileId(0), timezone: 'Europe/Berlin', run_id: RUN },
      { source_file_id: fileId(1), timezone: 'Asia/Tokyo', new_run_name: 'F2' },
    ]);
  });

  it('offers the units of the batch study first and sends the tag of that study', async () => {
    files.planBatch.mockResolvedValue(RECEIPT);
    await open(['a.csv']);
    const studies = await screen.findByRole('combobox', { name: 'Study' });
    await within(studies).findByRole('option', { name: 'Feed screen' });
    fireEvent.change(studies, { target: { value: STUDY } });
    fireEvent.change(destination('a.csv'), { target: { value: 'unit' } });

    const dialog = await screen.findByRole('dialog', { name: 'Planned unit for a.csv' });
    fireEvent.click(await within(dialog).findByRole('radio', { name: /^Vessel B/ }));
    const use = within(dialog).getByRole('button', { name: 'Use this unit' });
    await waitFor(() => expect(use).toBeEnabled());
    fireEvent.click(use);
    fireEvent.click(ingestButton());

    await waitFor(() => expect(files.planBatch).toHaveBeenCalled());
    expect(files.planBatch.mock.calls[0][0]).toMatchObject({
      rows: [
        {
          source_file_id: fileId(0),
          timezone: null,
          destination: { experiment_id: STUDY, unit_id: UNIT },
        },
      ],
      experiment_etags: { [STUDY]: STUDY_TAG },
    });
  });

  it('asks no timezone for elapsed times and sends none', async () => {
    files.planBatch.mockResolvedValue(RECEIPT);
    await open(['F2_b.csv']);
    await fillTemplate('{run}_{skip}.csv');
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    expect(screen.queryByRole('combobox', { name: 'Timezone' })).toBeNull();
    fireEvent.click(ingestButton());

    await waitFor(() => expect(files.planBatch).toHaveBeenCalled());
    expect(files.planBatch.mock.calls[0][0].rows).toEqual([
      { source_file_id: fileId(0), timezone: null, new_run_name: 'F2' },
    ]);
  });
});

describe('BatchView ingest', () => {
  it('names only the workbook with close Excel timestamps in a mixed batch', async () => {
    const read = batchRead({
      ingested: 2,
      files: [
        batchFile(0, { status: 'ingested', filename: 'ordinary.xlsx' }),
        batchFile(1, { status: 'ingested', filename: 'burst.xlsx', excel_time_rows: [7, 9] }),
      ],
    });
    files.ingestBatch.mockResolvedValue(read);
    files.readBatch.mockResolvedValue(read);
    await open([], { batchId: BATCH });

    const note = await screen.findByText(/less than 1 millisecond apart/);
    expect(note).toHaveTextContent('Rows 7 and 9 in burst.xlsx');
    expect(note).toHaveTextContent('CSV or ISO-8601 text');
    expect(screen.queryByRole('list', { name: 'Reasons' })).toBeNull();
  });

  it('keeps recovery and failure controls above paged Excel rows for a large batch', async () => {
    const code = 'value_not_numeric';
    const workbooks = Array.from({ length: 998 }, (_, i) =>
      batchFile(i, {
        status: 'ingested',
        filename: `burst-${i + 1}.xlsx`,
        excel_time_rows: [i + 2, i + 3],
      })
    );
    files.ingestBatch.mockRejectedValueOnce(new Error('Step interrupted'));
    files.readBatch.mockResolvedValue(
      batchRead({
        ingested: 998,
        failed: 1,
        pending: 1,
        reasons: [{ status: 'failed', code, count: 1 }],
        files: [
          ...workbooks,
          batchFile(998, { reason: { code, message: null, row: 4, column: 'B', cell: 'n/a' } }),
          batchFile(999, { status: 'pending' }),
        ],
      })
    );
    await open([], { batchId: BATCH });

    const heading = await screen.findByRole('heading', { name: /less than 1 millisecond apart/ });
    expect(screen.getByText('Step interrupted')).toAppearBefore(heading);
    expect(screen.getByRole('button', { name: 'Resume' })).toAppearBefore(heading);
    expect(screen.getByRole('button', { name: 'Download CSV' })).toAppearBefore(heading);
    expect(screen.getByRole('list', { name: 'Reasons' })).toAppearBefore(heading);
    expect(screen.getByText(/CSV or ISO-8601 text/)).toBeVisible();
    const list = within(screen.getByRole('list', { name: 'Affected files' }));
    expect(list.getAllByRole('listitem')).toHaveLength(50);
    const next = screen.getByRole('button', { name: 'Next' });
    for (let page = 1; page < 20; page++) fireEvent.click(next);
    expect(next).toBeDisabled();
    expect(list.getByText('burst-998.xlsx').parentElement).toHaveTextContent('Rows 999 and 1000');
  });

  it('retries a lost plan under its key through a rate limit, then steps until nothing is pending', async () => {
    files.planBatch.mockRejectedValueOnce(new NetworkError('Response lost'));
    files.planBatch.mockRejectedValueOnce(new APIError(429, 'Too Many Requests', {}));
    files.planBatch.mockResolvedValueOnce(RECEIPT);
    files.ingestBatch
      .mockResolvedValueOnce(batchRead({ pending: 1, ingesting: 1 }))
      .mockResolvedValueOnce(batchRead({ ingested: 2 }));
    files.readBatch.mockResolvedValue(batchRead({ ingested: 2 }));
    const { router } = await open(['F1_a.csv', 'F2_b.csv'], { layout: CLOCK });
    await fillTemplate('{run}_{skip}.csv');
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    fireEvent.click(ingestButton());
    await screen.findByText(/could not be confirmed/);
    fireEvent.click(ingestButton());
    await waitFor(() => expect(files.planBatch).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    fireEvent.click(ingestButton());

    await waitFor(() => expect(files.ingestBatch).toHaveBeenCalledTimes(2));
    const [[firstBody, firstKey], ...retries] = files.planBatch.mock.calls;
    expect(retries.map(([body, key]) => [body, key])).toEqual([
      [firstBody, firstKey],
      [firstBody, firstKey],
    ]);
    expect(firstBody).toMatchObject({
      source_profile_revision_id: REVISION,
      experiment_etags: {},
      rows: [
        { source_file_id: fileId(0), timezone: 'Europe/Berlin', run_id: RUN },
        { source_file_id: fileId(1), timezone: 'Europe/Berlin', new_run_name: 'F2' },
      ],
    });
    expect(files.ingestBatch).toHaveBeenCalledWith(BATCH, expect.anything());
    await waitFor(() =>
      expect(router.state.location.href).toBe(
        `/data-library/source-profiles/${PROFILE}/batch?revision=${REVISION}&batch=${BATCH}`
      )
    );
    expect(router.history.length).toBe(1);
    const counts = await screen.findByRole('status');
    await waitFor(() =>
      expect(within(counts).getByText('Ingested').nextSibling).toHaveTextContent('2')
    );
    expect(files.ingestBatch).toHaveBeenCalledTimes(2);
  });

  it('lists several hundred failures as one line per reason, most frequent first', async () => {
    const failed = (position: number, code: string) =>
      batchFile(position, {
        position,
        source_file_id: fileId(position),
        filename: `run-${position}.csv`,
        status: 'failed',
        run: null,
        reason: { code, message: null, row: 4, column: 'B', cell: 'n/a' },
      });
    const rows = [
      ...Array.from({ length: 120 }, (_, index) => failed(index, 'layout_not_matched')),
      ...Array.from({ length: 280 }, (_, index) => failed(120 + index, 'value_not_numeric')),
    ];
    const read = batchRead({
      failed: 400,
      reasons: [
        { status: 'failed', code: 'layout_not_matched', count: 120 },
        { status: 'failed', code: 'value_not_numeric', count: 280 },
      ],
      files: rows,
    });
    files.ingestBatch.mockResolvedValue(read);
    files.readBatch.mockResolvedValue(read);
    await open([], { batchId: BATCH });

    const reasons = await screen.findByRole('list', { name: 'Reasons' });
    const lines = within(reasons).getAllByRole('button');
    expect(lines.map((line) => line.textContent)).toEqual([
      '280FailedValue not numeric',
      '120FailedThis file no longer matches the revision.',
    ]);
    fireEvent.click(lines[0]);
    expect(lines[0]).toHaveAttribute('aria-expanded', 'true');
    expect(within(reasons).getByText('run-120.csv').parentElement).toHaveTextContent(
      'run-120.csv, row 4, column B, cell "n/a"'
    );
    expect(within(reasons).getAllByText(/^run-\d+\.csv$/)).toHaveLength(50);
    expect(within(reasons).getByText('230 more in the CSV')).toBeVisible();
    expect(files.planBatch).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    const [blob, name] = download.mock.calls[0];
    expect(name).toBe(`batch-${BATCH}-failures.csv`);
    const records = (await (blob as Blob).text()).split('\r\n');
    expect(records).toHaveLength(401);
    expect(records[0]).toBe('file,status,code,message,row,column,cell');
    expect(records[1]).toBe('run-0.csv,failed,layout_not_matched,,4,B,n/a');
  });
});

it('submits only the ingestible file when the page also has known and unknown duplicates', async () => {
  const page = staged(['future.csv', 'done.csv', 'new.csv'], ['done.csv']);
  Reflect.set(page.items[0], 'duplicate', 'reserved');
  files.planBatch.mockResolvedValue(RECEIPT);

  await open([], { page });

  expect(await screen.findByText('Skipped: Unknown duplicate status')).toBeVisible();
  expect(screen.getByText('Skipped: Already ingested')).toBeVisible();
  fireEvent.change(destination('new.csv'), { target: { value: 'new' } });
  fireEvent.click(ingestButton());

  await waitFor(() =>
    expect(files.planBatch).toHaveBeenCalledWith(
      {
        source_profile_revision_id: '33333333-3333-4333-8333-333333333333',
        rows: [
          {
            source_file_id: '11111111-1111-4111-8111-000000000002',
            timezone: null,
            new_run_name: 'new',
          },
        ],
        experiment_etags: {},
      },
      expect.any(String)
    )
  );
});

it('shows why the profile failed to load and loads it again on retry', async () => {
  profiles.get.mockRejectedValueOnce(new Error('Profile unavailable'));
  await open(['new.csv']);

  expect(await screen.findByText('Profile unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('combobox', { name: 'Destination of new.csv' })).toBeVisible();
});

it('shows why the staged files failed to load and loads them again on retry', async () => {
  const failure = new Error('Staged files unavailable');
  files.list.mockRejectedValueOnce(failure).mockRejectedValueOnce(failure);
  await open(['new.csv']);

  expect(await screen.findByText('Staged files unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('combobox', { name: 'Destination of new.csv' })).toBeVisible();
});

it('shows why the batch outcome failed to load and reads it again on retry', async () => {
  const failure = new Error('Batch read unavailable');
  files.ingestBatch.mockRejectedValueOnce(new Error('Step refused'));
  files.readBatch.mockRejectedValueOnce(failure).mockRejectedValueOnce(failure);
  await open([], { batchId: BATCH });

  expect(await screen.findByText('Batch read unavailable')).toBeVisible();
  expect(screen.getByText('Step refused')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('progressbar', { name: 'Ingest progress' })).toBeVisible();
});

it('shows a neutral state on a direct batch page with an unfamiliar revision state', async () => {
  const revision = approvedRevision(ELAPSED);
  Reflect.set(revision, 'state', 'reserved');

  await open(['new.csv'], { revision });

  expect(await screen.findByText('Unknown revision state')).toBeVisible();
  expect(screen.queryByRole('button', { name: /^Ingest \d+ files?$/ })).toBeNull();
});
