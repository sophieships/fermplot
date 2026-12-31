import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { archive } from '@/__tests__/archive-fixtures';
import { type ApiFetchStub, inTurn } from '@/__tests__/fetch-stub';
import { ingestionJob } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import {
  inspectionOf,
  previewOf,
  seriesListing,
  splitOutcome,
  splitReceipt,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { profileMatch } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import {
  INSPECTION,
  inspectionReply,
  JOB,
  PREVIEW,
  READ_SPLIT,
  SERIES,
  SOURCE_FILE,
  SPLIT,
  STAGE,
  stagedFile,
  stubUploadApi,
  uploads,
} from '../../__tests__/upload-api';
import { plainUploadAccepted } from '../../__tests__/upload-fixtures';
import { press, renderUpload, selectFiles } from './file-upload-harness';
import { semicolon } from './layout-review-fixtures';

let api: ApiFetchStub;
const first = '11111111-1111-4111-8111-111111111111';
const second = '22222222-2222-4222-8222-222222222222';
beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  api = stubUploadApi();
  api.on('post', STAGE, inTurn(stagedReceipt(first), stagedReceipt(second)));
  api.on('get', SOURCE_FILE, ({ pathParams }) => ({
    ...stagedFile,
    id: pathParams.source_file_id,
    sha256: pathParams.source_file_id[0].repeat(64),
  }));
  api.on('get', JOB, ingestionJob({ status: 'completed' }));
});
afterEach(() => vi.restoreAllMocks());

it('routes an unreadable CSV to layout review even after choosing a plain reader', async () => {
  api.on('get', INSPECTION, inspectionReply(semicolon));
  await renderUpload();
  await selectFiles(await archive([['R1.csv', 'Time (h);pH\n1;7']]));
  await screen.findByText('Needs one answer');
  fireEvent.change(screen.getByLabelText('Reader for drop.zip/R1.csv'), {
    target: { value: 'timeseries' },
  });
  expect(await screen.findByRole('button', { name: 'Close review' })).toBeEnabled();
  expect(screen.getByRole('button', { name: /Confirm runs/ })).toBeDisabled();
});

it('holds an exact header match if the saved layout cannot parse the rows', async () => {
  api.on('get', INSPECTION, inspectionReply(inspectionOf({ matches: [profileMatch('exact')] })));
  api.on(
    'post',
    PREVIEW,
    previewOf({
      refusal: { code: 'layout_unit_changed', message: 'Unit changed in row 3', context: {} },
    })
  );
  await renderUpload();
  await selectFiles(await archive([['R1.csv', 'a']]));
  expect(await screen.findByText('Unit changed in row 3')).toBeVisible();
  expect(screen.getByRole('button', { name: /Confirm runs/ })).toBeDisabled();
});

it('restages a worker failure on the same page and keeps its destination', async () => {
  api.on('get', JOB, ingestionJob({ status: 'failed' }));
  await renderUpload();
  await selectFiles(await archive([['R1.csv', 'a']]));
  await screen.findByText('Ready');
  await press('Confirm runs and import 1 file');
  fireEvent.click(await screen.findByRole('button', { name: 'Review again' }));
  expect(await screen.findByRole('button', { name: 'Close review' })).toBeVisible();
  expect(screen.getByLabelText('Run for drop.zip/R1.csv')).toHaveValue('R1');
  expect(api.requestsTo('post', STAGE)).toHaveLength(2);
  expect(api.lastRequest('get', INSPECTION).pathParams.source_file_id).toBe(second);
});

it('assigns differently named exports to one new run', async () => {
  await renderUpload();
  await selectFiles('online.csv', 'bench.csv');
  await screen.findByText('2 of 2 staged');
  for (const name of ['online.csv', 'bench.csv'])
    fireEvent.click(screen.getByLabelText('Select ' + name));
  fireEvent.change(screen.getByLabelText('Run for selected files'), { target: { value: 'Pilot' } });
  await press('Assign selected to new run');
  await press('Confirm runs and import 2 files');
  await waitFor(() => expect(uploads(api)).toHaveLength(2));
  expect(uploads(api)[0].get('new_run_name')).toBe('Pilot');
  expect(uploads(api)[1].get('run_id')).toBe(plainUploadAccepted.run_id);
});

it('lists only unread vessels when splitting a copy of a partly imported file', async () => {
  api.on('get', SOURCE_FILE, {
    ...stagedFile,
    duplicate: 'ingested',
    ingested_source: { id: first, run_id: second, name: 'plate.csv', status: 'completed' },
    imported_series: { labels: ['A01'], layout: { target: 'timeseries' } },
  });
  api.on('post', SERIES, seriesListing(['A01', 'A02']));
  api.on('post', SPLIT, splitReceipt);
  api.on('get', READ_SPLIT, splitOutcome(['A02'], {}));
  await renderUpload();
  await selectFiles('copy.csv', 'again.csv');
  await screen.findByText('Duplicate of copy.csv');
  await press('Review unread series');
  expect(await screen.findByText('A02')).toBeVisible();
  expect(screen.queryByText('A01')).toBeNull();
  await press('New run for each empty row');
  await press('Split into 1 run');
  expect(await screen.findByRole('table', { name: 'Series outcomes' })).toBeVisible();
  expect(api.lastRequest('post', SPLIT).body).toMatchObject({
    rows: [{ series: 'A02', new_run_name: 'copy A02' }],
  });
});
