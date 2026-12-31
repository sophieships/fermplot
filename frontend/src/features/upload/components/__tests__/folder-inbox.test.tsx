import { act, fireEvent, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ingestionJob } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { inspectionOf, previewOf } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { profileMatch } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import {
  FILE_KIND,
  INSPECTION,
  inspectionReply,
  JOB,
  PREVIEW,
  SOURCE_FILE,
  STAGE,
  settle,
  stagedFile,
  stagedFiles,
  stubUploadApi,
  uploads,
} from '../../__tests__/upload-api';
import { press, renderUpload } from './file-upload-harness';

const run = '11111111-1111-4111-8111-111111111112';
const inbox = {
  path_id: 'b'.repeat(64),
  version: 2,
  folder: 'Controller',
  layout: null,
  reader: null,
  suggestion: null,
  file_kind: 'timeseries' as const,
  previous: { version: 1, run_id: run, processing: false },
};
const arrival = { ...stagedFile, inbox };
const review = 'Review Controller / plate.csv, version 2';

function folderApi(items = [arrival]) {
  const api = stubUploadApi();
  api.on('get', STAGE, { schema_version: 1, next_cursor: null, items });
  api.on(
    'get',
    SOURCE_FILE,
    ({ pathParams }) =>
      items.find((row) => row.id === pathParams.source_file_id) ??
      new Response(null, { status: 404 })
  );
  api.on('get', JOB, ingestionJob({ status: 'completed' }));
  return api;
}

it('confirms the run and version through folder review without resending the export', async () => {
  const api = folderApi();
  await renderUpload();
  await press('Inbox');
  expect(screen.getByText('Version 2')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Version 1 already imported' })).toHaveAttribute(
    'href',
    '/runs/' + run
  );
  await press('Versions of Controller / plate.csv');
  expect(api.requestsTo('get', STAGE).at(-1)?.query.get('inbox_path')).toBe(inbox.path_id);
  await press(review);
  expect(await screen.findByText('Choose a run')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Version 1 already imported' })).toBeVisible();
  await press('Use plate as the new run name');
  expect(uploads(api)).toHaveLength(0);
  await press('Confirm runs and import 1 file');
  expect(stagedFiles(api)).toHaveLength(0);
  expect(api.requestsTo('post', FILE_KIND)).toHaveLength(0);
  expect(uploads(api)[0].get('staged_file_id')).toBe(stagedFile.id);
  expect(uploads(api)[0].get('new_run_name')).toBe('plate');
  expect(uploads(api)[0].has('run_id')).toBe(false);
});

it('names and links an identical manual import in both the inbox and folder review', async () => {
  const same = { id: stagedFile.id, name: 'manual.csv', run_id: run, status: 'completed' as const };
  const copy = {
    ...stagedFile,
    duplicate: 'ingested' as const,
    inbox: { ...inbox, same_file: same },
    ingested_source: same,
  };
  const api = folderApi([copy]);
  await renderUpload();
  await press('Inbox');
  expect(screen.getByRole('link', { name: /Duplicate of manual.csv/ })).toHaveAttribute(
    'href',
    '/runs/' + run
  );
  await press(review);
  expect(await screen.findByText('Duplicate of manual.csv')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Already imported · View run' })).toHaveAttribute(
    'href',
    '/runs/' + run
  );
  expect(screen.getByRole('button', { name: 'Confirm runs and import 0 files' })).toBeDisabled();
  expect(uploads(api)).toHaveLength(0);
  await press('Keep in inbox');
  expect(api.requestsTo('delete', SOURCE_FILE)).toHaveLength(0);
  expect(screen.getByRole('button', { name: 'Inbox' })).toBeVisible();
});

it('checks accepted readers and multiple vessels on the staged bytes before import', async () => {
  const second = { ...arrival, id: run, original_name: 'BR03.csv', sha256: 'f'.repeat(64) };
  const api = folderApi([arrival, second]);
  api.on('get', INSPECTION, ({ pathParams }) =>
    inspectionReply(
      inspectionOf(
        pathParams.source_file_id === run
          ? { vessels: ['BR03', 'BR04'] }
          : { accepted_readers: [], vessels: ['BR01'] }
      )
    )
  );
  await renderUpload();
  await press('Inbox');
  for (const box of screen.getAllByRole('checkbox', { name: /^Select Controller/ }))
    fireEvent.click(box);
  await press('Review selected (2)');
  expect(await screen.findByText(/This file holds several runs/)).toBeVisible();
  expect(screen.getByRole('combobox', { name: 'Reader for Controller/plate.csv' })).toHaveValue(
    'layout'
  );
  expect(screen.getAllByText('Needs one answer')).toHaveLength(2);
  expect(screen.getByRole('button', { name: 'Confirm runs and import 0 files' })).toBeDisabled();
  expect(uploads(api)).toHaveLength(0);
});

it('follows a large arrival through worker inspection and preview without uploading it again', async () => {
  vi.useFakeTimers();
  try {
    const api = folderApi([{ ...arrival, size_bytes: 50 * 1024 * 1024 }]);
    const job = '/api/source-files/{source_file_id}/jobs/{job_id}';
    api.on('get', INSPECTION, { job_id: 'inspection', state: 'queued' });
    api.on('get', job, inspectionReply(inspectionOf({ matches: [profileMatch('exact')] })));
    api.on('post', PREVIEW, { job_id: 'preview', state: 'running' });
    await renderUpload();
    await press('Inbox');
    await press(review);
    await act(() => vi.dynamicImportSettled());
    await act(async () => vi.advanceTimersByTimeAsync(10));
    expect(screen.getByText('Waiting to read file…')).toBeVisible();
    await act(async () => vi.advanceTimersByTimeAsync(1600));
    await settle();
    expect(api.lastRequest('get', job).pathParams).toEqual({
      source_file_id: stagedFile.id,
      job_id: 'inspection',
    });
    expect(screen.getByText('Reading file…')).toBeVisible();
    api.on('get', job, previewOf());
    await act(async () => vi.advanceTimersByTimeAsync(1600));
    await settle();
    expect(api.lastRequest('get', job).pathParams.job_id).toBe('preview');
    expect(screen.getByText('Choose a run')).toBeVisible();
    expect(stagedFiles(api)).toHaveLength(0);
    expect(uploads(api)).toHaveLength(0);
  } finally {
    vi.useRealTimers();
  }
});
