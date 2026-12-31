import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { archive } from '@/__tests__/archive-fixtures';
import { type ApiFetchStub, inTurn, refusal } from '@/__tests__/fetch-stub';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { fakeStorage } from '@/__tests__/session-storage';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { ingestionJob } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import {
  inspectionOf,
  seriesListing,
  splitOutcome,
  splitReceipt,
  stagedReceipt,
  workbookInspection,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  NEXT_REVISION_ID,
  PROFILE_ID,
  profileMatch,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import {
  FILE_KIND,
  INSPECTION,
  inspectionReply,
  PREVIEW,
  READ_SPLIT,
  READER_KEYS,
  REVISION,
  SERIES,
  SOURCE_FILE,
  SPLIT,
  STAGE,
  serveProfileCommands,
  stagedFile,
  stubUploadApi,
  UPLOAD,
  uploads,
} from '../../__tests__/upload-api';
import { plainUploadAccepted } from '../../__tests__/upload-fixtures';
import { press, renderUpload, selectFiles } from './file-upload-harness';
import { readings } from './layout-review-fixtures';

let api: ApiFetchStub;
const names = ['BR01', 'BR02', 'BR03', 'BR04', 'BR05', 'BR06', 'BR07', 'BR08'];
const first = '11111111-1111-4111-8111-111111111111';
const second = '22222222-2222-4222-8222-222222222222';
const third = '33333333-3333-4333-8333-333333333333';

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  api = stubUploadApi();
  api.on('get', '/api/ingestions/{job_id}', ingestionJob({ status: 'completed' }));
  let position = 0;
  api.on('post', STAGE, () => {
    const id = [first, second, third][position++] ?? position.toString(16) + first.slice(1);
    return stagedReceipt(id);
  });
  api.on('get', SOURCE_FILE, ({ pathParams }) => ({
    ...stagedFile,
    id: pathParams.source_file_id,
    sha256: pathParams.source_file_id[0].repeat(64),
  }));
});
afterEach(() => {
  vi.restoreAllMocks();
});

it('continues a shared run past a refusal', async () => {
  api.on(
    'post',
    UPLOAD,
    inTurn(plainUploadAccepted, refusal(422, 'No readings in this file'), plainUploadAccepted)
  );
  await renderUpload();
  await selectFiles(
    await archive([
      ['R2/controller.csv', 'a'],
      ['R2/empty.csv', 'b'],
      ['R2/offline.csv', 'c'],
    ])
  );
  await screen.findByText('3 of 3 staged');
  expect(screen.getByLabelText('Run for drop.zip/R2/controller.csv')).toHaveValue('');
  fireEvent.click(screen.getAllByRole('button', { name: 'Use R2 for files from this folder' })[0]);
  const send = await screen.findByRole('button', { name: 'Confirm runs and import 3 files' });
  expect(screen.getByLabelText('Run for drop.zip/R2/controller.csv')).toHaveValue('R2');
  expect(uploads(api)).toHaveLength(0);
  fireEvent.click(send);
  expect(await screen.findByText('No readings in this file')).toBeVisible();
  await waitFor(() => expect(uploads(api)).toHaveLength(3));
  const [created, , attached] = uploads(api);
  expect(created.get('new_run_name')).toBe('R2');
  expect(attached.get('run_id')).toBe(plainUploadAccepted.run_id);
  expect(attached.get('staged_file_id')).toBe(third);
});

it('uses the sheet vessel and skips imported files', async () => {
  api.on('get', '/api/runs', {
    runs: [runListItemFixture({ id: third, name: 'R1' })],
    total: 1,
    limit: 200,
    offset: 0,
  });
  api.on(
    'get',
    SOURCE_FILE,
    inTurn<typeof stagedFile>(stagedFile, {
      ...stagedFile,
      duplicate: 'ingested',
      sha256: 'b'.repeat(64),
      ingested_source: { id: first, name: 'Old run', run_id: second },
    })
  );
  api.on(
    'get',
    INSPECTION,
    inspectionReply(
      inspectionOf({
        vessels: ['R1'],
        sample: [
          { row: 1, cells: ['Vessel ID', 'pH'] },
          { row: 2, cells: ['R1', '7'] },
        ],
      })
    )
  );
  await renderUpload();
  await selectFiles('export.csv', 'old.csv');
  await screen.findByRole('link', { name: /Already imported/ });
  expect(screen.queryByText('Ready')).toBeNull();
  await press('Add to existing R1 · 2026-01-01');
  await press('Confirm runs and import 1 file');
  expect(uploads(api)).toHaveLength(1);
  expect(uploads(api)[0].get('run_id')).toBe(third);
});

it('reuses a reviewed layout on an exact match', async () => {
  api.on('post', FILE_KIND, { file_kind: null });
  const candidate = {
    ...inspectionReply(inspectionOf({ layout_fingerprint: 'shared' })),
    library: [
      {
        name: 'Chi.Bio',
        id: 'chibio',
        exact: true,
        choose_series: false,
        changes: [],
        draft: {
          layout: { target: 'timeseries' },
          channels: {},
          sample_order: null,
          timezone: null,
          source_file_id: first,
        },
      },
    ],
  };
  api.on('get', INSPECTION, candidate);
  await renderUpload();
  await selectFiles('R1.csv', 'R2.csv');
  await screen.findByText('2 of 2 staged');
  fireEvent.click(screen.getAllByRole('button', { name: 'Review layout' })[0]);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled());
  api.on('get', INSPECTION, inspectionReply(inspectionOf({ matches: [profileMatch('exact')] })));
  await press('Approve');
  expect(uploads(api)).toHaveLength(0);
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm runs and import 2 files' }));
  await waitFor(() =>
    expect(uploads(api).map((body) => body.get('source_profile_revision_id'))).toEqual([
      REVISION_ID,
      REVISION_ID,
    ])
  );
});

it('remembers mappings by analyzer, keys and units', async () => {
  const store = fakeStorage(new Map());
  vi.mocked(window.localStorage.setItem).mockImplementation(store.setItem);
  vi.mocked(window.localStorage.getItem).mockImplementation(store.getItem);
  api.on('post', FILE_KIND, { file_kind: null, reader: 'cedex_bio_ht' });
  api.on('get', READER_KEYS, ({ pathParams }) => ({
    schema_version: 1 as const,
    id: pathParams.source_file_id,
    reader: 'cedex_bio_ht' as const,
    keys: [{ key: 'GLU', unit: pathParams.source_file_id === third ? 'mg/L' : 'g/L' }],
  }));
  api.on('get', '/api/metrics', {
    metrics: [metricFixture('glucose', 'Glucose')],
    total: 1,
    limit: 100,
    offset: 0,
  });
  const view = await renderUpload();
  await selectFiles('R1.txt', 'R2.txt', 'R3.txt');
  await screen.findByText('3 of 3 staged');
  fireEvent.click(screen.getAllByRole('button', { name: 'Map metrics' })[0]);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Metric for GLU' }));
  await user.click(await screen.findByRole('option', { name: /Glucose/ }));
  await press('Use these metrics');
  expect(screen.getAllByText('Ready')).toHaveLength(2);
  expect(screen.getByText('Needs one answer')).toBeVisible();
  await press('Confirm runs and import 2 files');
  expect(
    uploads(api).map((body) => JSON.parse(String(body.get('assay_reader'))).analytes.GLU)
  ).toEqual(['glucose', 'glucose']);
  view.unmount();
  api.on('post', STAGE, inTurn(stagedReceipt(first), stagedReceipt(second)));
  await renderUpload();
  await selectFiles('R4.txt', 'R5.txt');
  expect(
    await screen.findByRole('button', { name: 'Confirm runs and import 2 files' })
  ).toBeEnabled();
});

it('copies a CSV reader choice across matching headers only', async () => {
  const same = inspectionReply(
    inspectionOf({ layout_fingerprint: 'same', accepted_readers: ['timeseries', 'assay'] })
  );
  api.on(
    'get',
    INSPECTION,
    inTurn(same, same, inspectionReply(inspectionOf({ layout_fingerprint: 'other' })))
  );
  await renderUpload();
  await selectFiles('A.csv', 'B.csv', 'C.csv');
  await screen.findByText('3 of 3 staged');
  fireEvent.change(screen.getByLabelText('Reader for A.csv'), { target: { value: 'assay' } });
  expect(screen.getByLabelText('Reader for B.csv')).toHaveValue('assay');
  expect(screen.getByLabelText('Reader for C.csv')).toHaveValue('timeseries');
});

it('asks once before creating a new R1 instead of using the older run', async () => {
  api.on('get', '/api/runs', {
    runs: [runListItemFixture({ id: third, name: 'R1' })],
    total: 1,
    limit: 200,
    offset: 0,
  });
  await renderUpload();
  await selectFiles('R1_controller.csv', 'R1_offline.csv');
  await screen.findByText('2 of 2 staged');
  expect(screen.queryByText('Ready')).toBeNull();
  fireEvent.click(screen.getAllByRole('button', { name: 'Create new R1 (2)' })[0]);
  await press('Confirm runs and import 2 files');
  await waitFor(() => expect(uploads(api)).toHaveLength(2));
  expect(uploads(api)[0].get('new_run_name')).toBe('R1 (2)');
  expect(uploads(api)[1].get('run_id')).toBe(plainUploadAccepted.run_id);
});

it('uses the filename or nearest reactor folder', async () => {
  const paths = [
    ...names.map((name) => 'Exp42/' + name + '.csv'),
    'R1/offline/data.csv',
    'R2/offline/data.csv',
    'Bioreactor 1/offline.csv',
    'Bioreactor 2/offline.csv',
  ];
  await renderUpload();
  await selectFiles(await archive(paths.map((path, index) => [path, String(index)])));
  await screen.findByText('12 of 12 staged');
  expect(
    screen.getAllByLabelText(/^Run for /).map((input) => (input as HTMLInputElement).value)
  ).toEqual([...names, 'R1', 'R2', 'Bioreactor 1', 'Bioreactor 2']);
});

it('holds back a file with several runs even when only R1 is in the sample', async () => {
  api.on(
    'get',
    INSPECTION,
    inTurn(
      inspectionReply(
        inspectionOf({
          vessels: ['R1', 'R2'],
          sample: [
            { row: 1, cells: ['Reactor'] },
            { row: 2, cells: ['R1'] },
          ],
        })
      ),
      inspectionReply(inspectionOf())
    )
  );
  await renderUpload();
  await selectFiles('samples.csv', 'R2.csv');
  await screen.findByText('2 of 2 staged');
  expect(screen.getByText(/This file holds several runs/)).toBeVisible();
  await press('Confirm runs and import 1 file');
  expect(uploads(api).map((body) => body.get('staged_file_id'))).toEqual([second]);
});

it('asks before using a saved series selection across matching files', async () => {
  serveProfileCommands(api, { target: 'timeseries', series: { select: 'R1' } });
  api.on('get', INSPECTION, inspectionReply(inspectionOf({ matches: [profileMatch('exact')] })));
  await renderUpload();
  await selectFiles('R1.csv', 'R2.csv');
  await screen.findByText('2 of 2 staged');
  expect(screen.queryByText('Ready')).toBeNull();
  expect(screen.getAllByText('Selected series · R1')).toHaveLength(2);
  await press('Use only R1 for R1');
  expect(screen.getAllByText('Ready')).toHaveLength(1);
  await press('Use only R1 for R2');
  expect(screen.getAllByText('Ready')).toHaveLength(2);
  fireEvent.change(screen.getByLabelText('Run for R2.csv'), { target: { value: 'Pilot' } });
  expect(screen.getByRole('button', { name: 'Use only R1 for Pilot' })).toBeEnabled();
  expect(screen.getAllByText('Ready')).toHaveLength(1);
});

it('keeps A’s layout when B changes', async () => {
  const layouts = [
    profileMatch('exact', { name: 'Controller', profileId: PROFILE_ID }),
    profileMatch('exact', { name: 'Offline', profileId: third, revisionId: NEXT_REVISION_ID }),
  ];
  api.on(
    'get',
    INSPECTION,
    inspectionReply(inspectionOf({ layout_fingerprint: 'shared', matches: layouts }))
  );
  api.on('get', REVISION, ({ pathParams }) => ({
    ...sourceProfile().revisions[0],
    id: pathParams.revision_id,
    profile_id: pathParams.profile_id,
    layout: { target: 'timeseries' },
    channels: {},
    sample_order: null,
    example_source_file_id: null,
  }));
  await renderUpload();
  await selectFiles('A.csv', 'B.csv');
  await screen.findByText('2 of 2 staged');
  for (const [index, label] of ['Controller', 'Offline'].entries()) {
    fireEvent.click(screen.getAllByRole('button', { name: 'Review layout' })[index]);
    fireEvent.click(await screen.findByRole('radio', { name: new RegExp(label) }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Use layout' })).toBeEnabled());
    await press('Use layout');
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: 'Review layout' })[0]).toBeEnabled()
    );
  }
  expect(screen.getByText(/Controller ·/)).toBeVisible();
  expect(screen.getByText(/Offline ·/)).toBeVisible();
  await press('Use A as the new run name');
  await press('Use B as the new run name');
  await press('Confirm runs and import 2 files');
  await waitFor(() =>
    expect(uploads(api).map((body) => body.get('source_profile_revision_id'))).toEqual([
      REVISION_ID,
      NEXT_REVISION_ID,
    ])
  );
});

it('asks separately for Exp42/BR01.csv and Exp43/BR01.csv', async () => {
  await renderUpload();
  const files = ['Exp42/BR01.csv', 'Exp43/BR01.csv'].map((path) => {
    const file = new File([path], 'BR01.csv');
    Object.defineProperty(file, 'webkitRelativePath', { value: path });
    return file;
  });
  await selectFiles(...files);
  await screen.findByText('2 of 2 staged');
  expect(screen.queryByText('Ready')).toBeNull();
  await press('Use Exp42 BR01 as the new run name');
  expect(screen.getAllByText('Ready')).toHaveLength(1);
  await press('Use Exp43 BR01 as the new run name');
  await press('Confirm runs and import 2 files');
  await waitFor(() =>
    expect(uploads(api).map((body) => body.get('new_run_name'))).toEqual([
      'Exp42 BR01',
      'Exp43 BR01',
    ])
  );
});

it('keeps R1 in Week13 separate after importing R1 from Week12', async () => {
  await renderUpload();
  await selectFiles(
    await archive(
      [
        ['R1/online.csv', 'a'],
        ['R1/offline.csv', 'b'],
      ],
      'Week12.zip'
    )
  );
  await screen.findByText('2 of 2 staged');
  fireEvent.click(screen.getAllByRole('button', { name: 'Use R1 for files from this folder' })[0]);
  await press('Confirm runs and import 2 files');
  await waitFor(() => expect(uploads(api)).toHaveLength(2));
  await selectFiles(await archive([['R1/online.csv', 'c']], 'Week13.zip'));
  await screen.findByText('1 of 1 staged');
  await press('Use Week13 R1 as the new run name');
  await press('Confirm runs and import 1 file');
  await waitFor(() => expect(uploads(api)[2].get('new_run_name')).toBe('Week13 R1'));
  expect(uploads(api)[2].has('run_id')).toBe(false);
});

it.each([true, false])('reads BR03 from the selected worksheet (saved %s)', async (saved) => {
  const sheet = profileMatch('exact', { sheet: 'BR03' });
  const matches = saved
    ? [sheet]
    : [
        sheet,
        profileMatch('exact', { sheet: 'BR02', profileId: third, revisionId: NEXT_REVISION_ID }),
      ];
  api.on('get', INSPECTION, ({ query }) => {
    const selected = query.get('sheet') ?? 'BR01';
    return inspectionReply(
      inspectionOf({
        matches,
        container: { kind: 'workbook', sheet: selected, header_rows: 1 },
        vessels: [selected],
      })
    );
  });
  await renderUpload();
  await selectFiles(await archive([['sheets.xlsx', 'a']]));
  await screen.findByText('1 of 1 staged');
  if (!saved) {
    await press('Review layout');
    fireEvent.click(await screen.findByRole('radio', { name: /BR03/ }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Use layout' })).toBeEnabled());
    await press('Use layout');
  }
  await waitFor(() =>
    expect(screen.getByLabelText('Run for drop.zip/sheets.xlsx')).toHaveValue('BR03')
  );
  await press('Confirm runs and import 1 file');
  expect(uploads(api)[0].get('new_run_name')).toBe('BR03');
});

it('reprocesses a failed file and shows failure', async () => {
  api.on('get', '/api/runs', {
    runs: [runListItemFixture({ id: third, name: 'R1' })],
    total: 1,
    limit: 200,
    offset: 0,
  });
  api.on('get', SOURCE_FILE, {
    ...stagedFile,
    ingested_source: { id: first, name: 'R1.csv', status: 'failed', run_id: third },
  });
  api.on('post', UPLOAD, { ...plainUploadAccepted, status: 'failed', run_id: third });
  await renderUpload();
  await selectFiles(await archive([['R1.csv', 'a']]));
  await screen.findByText('1 of 1 staged');
  await press('Add to existing R1 · 2026-01-01');
  await press('Confirm runs and import 1 file');
  expect(await screen.findByText(/The import failed/)).toBeVisible();
  expect(uploads(api)[0].get('force_reprocess')).toBe('true');
});

it('keeps Time (h) exports with no mapped channel out of the import', async () => {
  api.on('get', INSPECTION, inspectionReply(inspectionOf({ has_resolved_metric: false })));
  await renderUpload();
  await selectFiles(await archive([['R1.csv', 'Time (h),mystery\n1,2']]));
  await screen.findByText('1 of 1 staged');
  expect(screen.getByText('Needs one answer')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Review layout' })).toBeEnabled();
  expect(screen.getByRole('button', { name: /Confirm runs/ })).toBeDisabled();
});

it.each([true, false])('confirms the eight existing BR runs together (new %s)', async (create) => {
  const runs = names.map((name, index) =>
    runListItemFixture({
      name,
      id: String(index) + third.slice(1),
      created_at: '2026-12-02T10:00:00Z',
    })
  );
  api.on('get', '/api/runs', { runs, total: 8, limit: 200, offset: 0 });
  await renderUpload();
  await selectFiles(await archive(names.map((name) => ['Run42/' + name + '.csv', name])));
  await screen.findByText('8 of 8 staged');
  await press(create ? 'Create 8 new runs' : 'Add to the existing 8');
  await press('Confirm runs and import 8 files');
  await waitFor(() => expect(uploads(api)).toHaveLength(8));
  expect(uploads(api).map((body) => body.get(create ? 'new_run_name' : 'run_id'))).toEqual(
    create ? names.map((name) => name + ' (2)') : runs.map((run) => run.id)
  );
});

it('splits HPLC.xlsx into the BR01 and BR02 runs created by the same drop', async () => {
  const labels = ['BR01', 'BR02'];
  const inspection = inspectionReply(
    inspectionOf({
      vessels: labels,
      container: { kind: 'workbook', sheet: 'HPLC', header_rows: 1 },
      proposal: {
        ...workbookInspection.proposal,
        questions: [],
        fields: {
          ...workbookInspection.proposal.fields,
          'container.sheet': 'HPLC',
          'header.find': ['Time (h)', 'pH', 'Reactor'],
          'columns.2': { role: 'series_key' },
          series: { select: 'BR01' },
        },
      },
    })
  );
  api.on('get', INSPECTION, ({ pathParams }) =>
    pathParams.source_file_id === third ? inspection : inspectionReply(inspectionOf())
  );
  api.on('post', PREVIEW, readings);
  api.on('post', SERIES, seriesListing(labels));
  api.on(
    'post',
    UPLOAD,
    inTurn({ ...plainUploadAccepted, run_id: first }, { ...plainUploadAccepted, run_id: second })
  );
  api.on('post', SPLIT, splitReceipt);
  api.on('get', READ_SPLIT, splitOutcome(labels, {}));
  await renderUpload();
  await selectFiles('BR01.csv', 'BR02.csv', 'HPLC.xlsx');
  await screen.findByText('3 of 3 staged');
  await press('Confirm runs and import 2 files');
  await waitFor(() => expect(screen.getByRole('button', { name: 'Review layout' })).toBeEnabled());
  await press('Review layout');
  fireEvent.click(await screen.findByRole('button', { name: 'Split into runs' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Split into 2 runs' }));
  expect(await screen.findByRole('table', { name: 'Series outcomes' })).toBeVisible();
  expect(screen.getByText(/Split submitted/)).toBeVisible();
  expect(api.lastRequest('post', SPLIT).body).toMatchObject({
    rows: [
      { series: 'BR01', run_id: first },
      { series: 'BR02', run_id: second },
    ],
  });
  expect(screen.queryByText(/This file holds several runs/)).toBeNull();
});
