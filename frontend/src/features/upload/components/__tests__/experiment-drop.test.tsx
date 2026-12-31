import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { archive } from '@/__tests__/archive-fixtures';
import { type ApiFetchStub, inTurn, refusal } from '@/__tests__/fetch-stub';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { fakeStorage } from '@/__tests__/session-storage';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { ingestionJob } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { inspectionOf, stagedReceipt } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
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
  READER_KEYS,
  REVISION,
  SOURCE_FILE,
  STAGE,
  serveProfileCommands,
  stagedFile,
  stubUploadApi,
  UPLOAD,
  uploads,
} from '../../__tests__/upload-api';
import { plainUploadAccepted } from '../../__tests__/upload-fixtures';
import { press, renderUpload, selectFiles } from './file-upload-harness';

let api: ApiFetchStub;
const first = '11111111-1111-4111-8111-111111111111';
const second = '22222222-2222-4222-8222-222222222222';
const third = '33333333-3333-4333-8333-333333333333';

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  api = stubUploadApi();
  api.on('get', '/api/ingestions/{job_id}', ingestionJob({ status: 'completed' }));
  api.on('post', STAGE, inTurn(stagedReceipt(first), stagedReceipt(second), stagedReceipt(third)));
  api.on('get', SOURCE_FILE, ({ pathParams }) => ({
    ...stagedFile,
    id: pathParams.source_file_id,
    sha256: pathParams.source_file_id[0].repeat(64),
  }));
});
afterEach(() => {
  vi.restoreAllMocks();
});

it('confirms once, creates a shared run and continues past a refused file', async () => {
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

it('uses a vessel from the sheet and skips a file already in this workspace', async () => {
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

it('applies one reviewed layout to the second file only after an exact server match', async () => {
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

it('shares the analyzer map only for the same reader, keys and units and remembers it next time', async () => {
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
  const same = inspectionReply(inspectionOf({ layout_fingerprint: 'same' }));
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

it('keeps BR01 through BR08 separate inside Exp42 and looks above offline folders', async () => {
  const names = ['BR01', 'BR02', 'BR03', 'BR04', 'BR05', 'BR06', 'BR07', 'BR08'];
  const paths = [
    ...names.map((name) => 'Exp42/' + name + '.csv'),
    'R1/offline/data.csv',
    'R2/offline/data.csv',
  ];
  let index = 0;
  api.on('post', STAGE, () => stagedReceipt(String(index++) + first.slice(1)));
  await renderUpload();
  await selectFiles(await archive(paths.map((path, index) => [path, String(index)])));
  await screen.findByText('10 of 10 staged');
  expect(
    screen.getAllByLabelText(/^Run for /).map((input) => (input as HTMLInputElement).value)
  ).toEqual([...names, 'R1', 'R2']);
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
  fireEvent.click(screen.getAllByRole('button', { name: 'Use only R1 for this layout' })[0]);
  expect(screen.getAllByText('Ready')).toHaveLength(2);
});

it('keeps the chosen layout for A when B gets a different answer', async () => {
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
