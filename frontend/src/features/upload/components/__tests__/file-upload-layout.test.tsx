import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, inTurn, refusal } from '@/__tests__/fetch-stub';
import { fakeStorage, sessionStore } from '@/__tests__/session-storage';
import { ingestionJob, ingestionResult } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import {
  inspectionOf,
  previewAccounting,
  previewOf,
  STAGED_ID,
  seriesListing,
  splitOutcome,
  splitReceipt,
  stagedReceipt,
  workbookInspection,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  PREVIEW_DIGEST,
  PROFILE_ID,
  profileMatch,
  REVISION_ID,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type {
  SourceFileInspection,
  SourceFileSplitReceipt,
} from '@/lib/api/endpoints/source-files';
import {
  APPROVE,
  COUNT,
  dropConnection,
  expectStaged,
  FILE_KIND,
  INSPECTION,
  inspectionReply,
  JOB,
  PREVIEW,
  replayKey,
  SERIES,
  SOURCE_FILE,
  SPLIT,
  STAGE,
  serveProfileCommands,
  settle,
  stagedFile,
  stubUploadApi,
  UPLOAD,
  uploads,
} from '../../__tests__/upload-api';
import { plainUploadAccepted as accepted } from '../../__tests__/upload-fixtures';
import { press, renderUpload, SCOPE, selectFiles, textFile } from './file-upload-harness';
import { DAY_FIRST, readings, STAGED, semicolon } from './layout-review-fixtures';

const PLATE_FILE = textFile('plate.csv');

let api: ApiFetchStub;
let tab: Map<string, string>;

async function openLayout(file: File, scopeKey = SCOPE) {
  api.on('post', FILE_KIND, { file_kind: null });
  const view = await renderUpload({ scopeKey }, { scopeKey });
  await selectFiles(file);
  fireEvent.click(await vi.waitFor(() => screen.getByRole('button', { name: 'Review layout' })));
  await settle();
  return view;
}

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  tab = sessionStore();
  api = stubUploadApi();
});

it.each([true, false])(
  'requires a choice before previewing a near match (exact %s)',
  async (exact) => {
    api.on('get', INSPECTION, {
      ...inspectionReply(inspectionOf()),
      library: [
        {
          name: 'Chi.Bio',
          id: 'chibio',
          exact,
          choose_series: false,
          changes: [],
          draft: {
            layout: { target: 'timeseries' },
            channels: {},
            sample_order: null,
            timezone: null,
            source_file_id: STAGED_ID,
          },
        },
      ],
    });
    await openLayout(PLATE_FILE);
    const builtIn = await screen.findByRole('combobox', { name: 'Built-in layout' });
    if (!exact) {
      expect(builtIn).toHaveValue('');
      expect(api.requestsTo('post', PREVIEW)).toHaveLength(0);
      fireEvent.change(builtIn, { target: { value: 'chibio' } });
    }
    expect(builtIn).toHaveValue('chibio');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled());
    await press('Approve');
    expect(uploads(api)[0].get('source_profile_revision_id')).toBe(REVISION_ID);
  }
);

describe('a profile revision', () => {
  function inspection(overrides: Partial<SourceFileInspection>) {
    return inspectionReply(
      inspectionOf({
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
      })
    );
  }

  beforeEach(() => {
    vi.useFakeTimers();
    api.on('get', JOB, ingestionJob({ id: accepted.job_id, status: 'pending' }));
    api.on('get', COUNT, { count: 2 });
  });

  afterEach(() => vi.useRealTimers());

  const advance = async (ms: number) => {
    await act(async () => vi.advanceTimersByTimeAsync(ms));
    await settle();
  };

  async function reviewLayout(filename = 'export.tsv') {
    await openLayout(textFile(filename));
    await advance(10);
  }

  it('resumes an inspection after reload, cancels it and retries without restaging', async () => {
    const job = '/api/source-files/{source_file_id}/jobs/{job_id}';
    api.on('get', INSPECTION, { job_id: 'inspection', state: 'queued' });
    const first = await openLayout(PLATE_FILE);
    await advance(10);
    expect(screen.getByText('Waiting to read file…')).toBeVisible();
    first.unmount();

    api.on('get', job, { job_id: 'inspection', state: 'running' });
    await renderUpload();
    await advance(10);
    expect(screen.getByText('Reading file…')).toBeVisible();
    expect(api.lastRequest('get', job).pathParams).toEqual({
      source_file_id: STAGED_ID,
      job_id: 'inspection',
    });
    api.on('delete', job, new Response(null, { status: 204 }));
    await press('Cancel review');
    expect(api.lastRequest('delete', job).pathParams.job_id).toBe('inspection');
    api.on('get', job, refusal(409, { code: 'source_preview_cancelled' }));
    await advance(1800);
    expect(screen.getByText(/Review cancelled/)).toBeVisible();
    api.on('get', INSPECTION, inspectionReply(semicolon));
    await press('Retry');
    await advance(10);
    expect(screen.getByRole('heading', { name: 'Review the layout' })).toBeVisible();
    expect(api.requestsTo('post', STAGE)).toHaveLength(1);
  });

  it('restores the profile name after a completed inspection without restaging', async () => {
    api.on('get', INSPECTION, inspectionReply(semicolon));
    const first = await openLayout(PLATE_FILE);
    await advance(10);
    fireEvent.change(screen.getByLabelText('Profile name'), {
      target: { value: 'Plate from lab' },
    });
    first.unmount();
    await renderUpload();
    await advance(10);
    expect(screen.getByLabelText('Profile name')).toHaveValue('Plate from lab');
    expect(stageKeys()).toHaveLength(1);
  });

  it('retries a failed worker read without staging again', async () => {
    api.on('get', INSPECTION, refusal(503, { code: 'source_preview_failed' }));
    await reviewLayout();
    expect(screen.getByText(/Could not finish reading/)).toBeVisible();
    api.on('get', INSPECTION, inspectionReply(semicolon));
    await press('Retry');
    await advance(10);
    expect(screen.getByRole('heading', { name: 'Review the layout' })).toBeVisible();
    expect(stageKeys()).toHaveLength(1);
  });

  it.each([true, false])(
    'shows a single file-specific time note only for close Excel dates (close = %s)',
    async (close) => {
      const match = profileMatch('exact');
      const filename = 'readings.xlsx';
      const excel_time_rows: [number, number] | null = close ? [2, 3] : null;
      api.on('get', INSPECTION, inspectionReply({ ...workbookInspection, matches: [match] }));
      serveProfileCommands(api, { target: 'timeseries' });
      api.on('post', PREVIEW, previewOf({ accounting: previewAccounting({ excel_time_rows }) }));
      api.on('post', UPLOAD, { ...accepted, filename, source_profile: match.profile });
      api.on(
        'get',
        JOB,
        ingestionJob({
          status: 'completed',
          result: ingestionResult({ filename, excel_time_rows }),
        })
      );

      await reviewLayout(filename);
      expect(screen.getByRole('region', { name: 'Readings' })).toBeVisible();
      const note = /less than 1 millisecond apart/;
      expect(screen.queryAllByText(note)).toHaveLength(close ? 1 : 0);
      if (close) expect(screen.getByText(note)).toHaveTextContent('Rows 2 and 3');
      await press('Upload');
      await advance(1000);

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
    api.on('get', INSPECTION, inspection({ matches: [match] }));
    serveProfileCommands(api, { target: 'samples' });
    api.on('post', PREVIEW, previewOf({ accounting: previewAccounting() }));
    api.on('post', UPLOAD, { ...accepted, source_profile: match.profile });
    await reviewLayout();
    await press('Upload');

    const [formData] = uploads(api);
    expect(formData.get('staged_file_id')).toBe(STAGED_ID);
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
    api.on(
      'get',
      INSPECTION,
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
            'columns.0': {
              role: 'time',
              time: { kind: 'timestamp', format: 'dd.mm.yyyy hh:mm:ss' },
            },
            'columns.1': { role: 'value', time_column: 0 },
          },
          questions: [],
        },
      })
    );
    api.on(
      'post',
      PREVIEW,
      previewOf({ accounting: previewAccounting({ rows_read: 1 }), preview_digest: PREVIEW_DIGEST })
    );
    const approved = {
      id: PROFILE_ID,
      name: 'export',
      revision: { id: REVISION_ID, revision_number: 1 },
    };
    api.on('post', UPLOAD, { ...accepted, source_profile: approved });
    await reviewLayout();
    await press('Approve');
    await advance(10);

    const approval = api.lastRequest('post', APPROVE);
    expect(approval.pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: REVISION_ID });
    expect(approval.body).toEqual({ preview_digest: PREVIEW_DIGEST, source_file_id: STAGED_ID });
    expect(replayKey(approval)).toEqual(expect.any(String));
    expect(api.lastRequest('get', COUNT).query.get('source_profile_revision_id')).toBe(REVISION_ID);
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
    expect(screen.getByText('· 2 staged files match')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Batch ingest' })).toHaveAttribute(
      'href',
      `/data-library/source-profiles/${PROFILE_ID}/batch?revision=${REVISION_ID}`
    );
  });
});

it('switches to batch staging when more files are added', async () => {
  await renderUpload();
  const one = await selectFiles('one.csv');
  expect(await screen.findByRole('button', { name: 'Upload' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Stage / })).toBeNull();
  const others = await selectFiles('two.csv', 'three.csv');

  await waitFor(() => expect(screen.getByText('3 of 3 staged')).toBeInTheDocument());
  expectStaged(api, [...one, ...others]);
  expect(screen.getByRole('heading', { name: 'Files to import' })).toBeVisible();
});

it('allows failed imports to be read again and lists remaining staged copies on return', async () => {
  const store = fakeStorage(new Map());
  vi.mocked(window.localStorage.setItem).mockImplementation(store.setItem);
  vi.mocked(window.localStorage.getItem).mockImplementation(store.getItem);
  api.on('get', SOURCE_FILE, {
    ...stagedFile,
    duplicate: 'ingested',
    ingested_source: { id: STAGED_ID, name: 'failed', run_id: STAGED_ID, status: 'failed' },
  });
  api.on('get', INSPECTION, inspectionReply(inspectionOf()));
  const view = await renderUpload();
  await selectFiles('plate.csv', 'other.csv');
  await screen.findByText('2 of 2 staged');
  expect(screen.queryByText(/Already imported/)).toBeNull();
  expect(screen.getByText('Duplicate of plate.csv')).toBeVisible();
  view.unmount();
  api.on('get', STAGE, {
    schema_version: 1,
    items: [stagedFile, { ...stagedFile, id: 'another', original_name: 'unrelated.csv' }],
    next_cursor: null,
  });
  await renderUpload();
  expect(await screen.findByText('Still staged from the last drop (1)')).toBeVisible();
  expect(screen.getByText('plate.csv')).toBeVisible();
  expect(screen.queryByText('unrelated.csv')).toBeNull();
});

it('makes the other identical file available when the first is removed', async () => {
  api.on('get', INSPECTION, inspectionReply(inspectionOf()));
  await renderUpload();
  await selectFiles('R1.csv', 'R2.csv');
  await screen.findByText('2 of 2 staged');
  expect(screen.getByText('Duplicate of R1.csv')).toBeVisible();
  await press('Remove R1.csv');
  await screen.findByText('1 of 1 staged');
  expect(screen.queryByText('Duplicate of R1.csv')).toBeNull();
  expect(screen.getByText('Ready')).toBeVisible();
});

it('keeps a staged file staged when the selection goes down to one file and back', async () => {
  await renderUpload();
  const first = await selectFiles('a.csv', 'b.csv');

  await screen.findByText('2 of 2 staged');
  fireEvent.click(screen.getByRole('button', { name: 'Remove a.csv' }));
  await screen.findByText('1 of 1 staged');
  expect(api.requestsTo('delete', SOURCE_FILE)).toHaveLength(1);
  const added = await selectFiles('c.csv');

  await screen.findByText('2 of 2 staged');
  expectStaged(api, [...first, ...added]);
});

const original = { id: '22222222-2222-4222-8222-222222222222', name: 'Original plate.csv' };

function serveSplitLayout() {
  api.on('get', INSPECTION, {
    ...inspectionReply(semicolon),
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
  api.on('post', PREVIEW, readings);
  api.on('post', SERIES, seriesListing(['B1']));
}

const stageKeys = () => api.requestsTo('post', STAGE).map(replayKey);

it('replays staging and the held split when the same file is selected on a reopened upload page', async () => {
  serveSplitLayout();
  const stagedByKey = new Map<string, string>();
  api.on('post', STAGE, (request) => {
    const key = replayKey(request) ?? '';
    const id = stagedByKey.get(key) ?? (stagedByKey.size === 0 ? STAGED : 'different-staged-id');
    stagedByKey.set(key, id);
    return { ...stagedReceipt(id), idempotency_key: key };
  });
  api.on('post', SPLIT, inTurn<SourceFileSplitReceipt>(dropConnection, splitReceipt));
  api.on('get', '/api/source-file-splits/{split_id}', splitOutcome(['B1'], {}));

  const first = await openLayout(PLATE_FILE);
  fireEvent.click(await screen.findByRole('button', { name: 'Split into runs' }));
  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Split into 1 run' }));
  await screen.findByText(/The result could not be confirmed/);
  expect(api.lastRequest('post', SPLIT).body).toMatchObject({
    timezone: 'UTC',
    rows: [{ series: 'B1', new_run_name: 'plate B1' }],
  });
  expect(tab.size).toBe(2);
  first.unmount();
  api.on('get', INSPECTION, refusal(404, 'The split consumed the staged file'));

  await openLayout(PLATE_FILE);
  expect(stageKeys()[1]).toBe(stageKeys()[0]);
  expect(await screen.findByRole('link', { name: 'plate B1' })).toBeVisible();
  const [lost, replayed] = api.requestsTo('post', SPLIT);
  expect(lost.pathParams).toEqual({ source_file_id: STAGED });
  expect(replayed.pathParams).toEqual(lost.pathParams);
  expect(replayed.body).toEqual(lost.body);
  expect(replayKey(replayed)).toBe(replayKey(lost));
  expect(api.requestsTo('post', SPLIT)).toHaveLength(2);
  expect(api.requestsTo('get', INSPECTION)).toHaveLength(1);
  expect(tab.size).toBe(0);
});

it.each([
  ['name', 'another.csv', 'a,b\n1,2', 1234, 'user:workspace'],
  ['size', 'plate.csv', 'a,b\n1,200', 1234, 'user:workspace'],
  ['last-modified time', 'plate.csv', 'a,b\n1,2', 5678, 'user:workspace'],
  ['workspace', 'plate.csv', 'a,b\n1,2', 1234, 'user:another-workspace'],
])('uses a fresh staging key when the %s changes', async (_field, name, bytes, time, workspace) => {
  api.on('post', STAGE, dropConnection);
  const first = await openLayout(PLATE_FILE);
  await screen.findByText(/The result could not be confirmed/);
  first.unmount();

  await openLayout(textFile(name, bytes, time), workspace);
  await screen.findByText(/The result could not be confirmed/);
  expect(stageKeys()[1]).not.toBe(stageKeys()[0]);
});

it('clears an uncertain staging hold after its receipt is recovered', async () => {
  serveSplitLayout();
  api.on('post', STAGE, inTurn(dropConnection, stagedReceipt()));
  const first = await openLayout(PLATE_FILE);
  await screen.findByText(/The result could not be confirmed/);
  expect(tab.size).toBe(1);
  first.unmount();

  await openLayout(PLATE_FILE);
  await screen.findByRole('heading', { name: 'Review the layout' });
  expect(stageKeys()[1]).toBe(stageKeys()[0]);
  expect([...tab.values()].map((value) => JSON.parse(value))).toEqual([
    expect.objectContaining({ stagedId: STAGED }),
  ]);
});

it('shows the original source and disables a new split of its staged duplicate', async () => {
  serveSplitLayout();
  api.on('get', SOURCE_FILE, {
    ...stagedFile,
    duplicate: 'ingested',
    ingested_source: { ...original, run_id: STAGED },
  });
  await openLayout(PLATE_FILE);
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
  expect(api.requestsTo('post', SPLIT)).toEqual([]);
});

it('shows the source and its run link when the server refuses a split from a stale page', async () => {
  serveSplitLayout();
  api.on(
    'post',
    SPLIT,
    refusal(409, {
      code: 'source_file_duplicate',
      ingested_source: { ...original, run_id: STAGED },
    })
  );
  await openLayout(PLATE_FILE);
  const split = await screen.findByRole('button', { name: 'Split into runs' });
  await act(async () => fireEvent.click(split));
  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Split into 1 run' }));

  const refused = within(await screen.findByRole('alert'));
  expect(refused.getByText(/This file matches an ingested source/)).toBeVisible();
  expect(refused.getByRole('link', { name: original.name })).toHaveAttribute(
    'href',
    `/runs/${STAGED}?tab=mappings#data-source-${original.id}`
  );
});

it('keeps folder paths and continues after an unreadable file', async () => {
  api.on('get', INSPECTION, inspectionReply(inspectionOf()));
  api.on('post', STAGE, inTurn(refusal(413, { code: 'upload_too_large' }), stagedReceipt()));
  await renderUpload();
  const files = ['A', 'B'].map((folder) => {
    const file = textFile('offline.csv');
    Object.defineProperty(file, 'webkitRelativePath', { value: folder + '/offline.csv' });
    return file;
  });
  fireEvent.change(screen.getByLabelText('Browse for folder'), { target: { files } });
  const useName = await screen.findByRole('button', { name: 'Use offline as the new run name' });
  expect(screen.queryByText('Ready')).toBeNull();
  fireEvent.click(useName);
  expect(await screen.findByText('Ready')).toBeVisible();
  expect(screen.getByText('A/offline.csv')).toBeVisible();
  expect(screen.getByText('B/offline.csv')).toBeVisible();
  expect(screen.getByText(/Not readable · This file exceeds/)).toBeVisible();
});
