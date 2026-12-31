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
import { profileMatch, REVISION_ID } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import {
  FILE_KIND,
  INSPECTION,
  inspectionReply,
  READER_KEYS,
  SOURCE_FILE,
  STAGE,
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
    runs: [runListItemFixture({ id: third, name: 'F4' })],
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
        sample: [
          { row: 1, cells: ['Vessel ID', 'pH'] },
          { row: 2, cells: ['F4', '7'] },
        ],
      })
    )
  );
  await renderUpload();
  await selectFiles('export.csv', 'old.csv');
  await screen.findByRole('link', { name: /Already imported/ });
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
  await selectFiles('A.txt', 'B.txt', 'C.txt');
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
  await selectFiles('D.txt', 'E.txt');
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
