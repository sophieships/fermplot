import { screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { STAGE, stagedFile, stagedFiles, stubUploadApi, uploads } from '../../__tests__/upload-api';
import { press, readAs, renderUpload } from './file-upload-harness';

it('shows folder readings and imports only the chosen staged version after confirmation', async () => {
  const api = stubUploadApi();
  const inbox = {
    path_id: 'b'.repeat(64),
    version: 1,
    folder: 'Controller',
    layout: null,
    reader: null,
    suggestion: null,
    file_kind: null,
  };
  api.on('get', STAGE, {
    schema_version: 1,
    next_cursor: null,
    items: [
      {
        ...stagedFile,
        inbox: {
          ...inbox,
          version: 2,
          file_kind: 'timeseries',
          previous: {
            version: 1,
            run_id: '11111111-1111-4111-8111-111111111112',
            processing: false,
          },
        },
      },
      {
        ...stagedFile,
        id: '11111111-1111-4111-8111-111111111111',
        original_name: 'unknown.xlsx',
        inbox: { ...inbox, path_id: 'c'.repeat(64) },
      },
    ],
  });
  await renderUpload();
  await press('Inbox');
  expect(screen.getByText('Ready')).toBeVisible();
  expect(screen.getByText('Needs review')).toBeVisible();
  expect(screen.getByText('Version 2')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Version 1 already imported' })).toHaveAttribute(
    'href',
    '/runs/11111111-1111-4111-8111-111111111112'
  );
  await press('Versions of Controller / plate.csv');
  expect(api.requestsTo('get', STAGE).at(-1)?.query.get('inbox_path')).toBe(inbox.path_id);
  await press('Review Controller / plate.csv, version 2');
  expect(screen.getByRole('link', { name: 'Version 1 already imported' })).toBeVisible();
  expect(readAs()).toHaveValue('timeseries');
  expect(uploads(api)).toHaveLength(0);
  await press('Import as a new run');
  expect(stagedFiles(api)).toHaveLength(0);
  expect(uploads(api)[0].get('staged_file_id')).toBe(stagedFile.id);
  expect(uploads(api)[0].has('run_id')).toBe(false);
});

it('links an identical manual import from the inbox and review without creating another run', async () => {
  const api = stubUploadApi();
  const run = '11111111-1111-4111-8111-111111111112';
  api.on('get', STAGE, {
    schema_version: 1,
    next_cursor: null,
    items: [
      {
        ...stagedFile,
        duplicate: 'ingested',
        inbox: {
          path_id: 'b'.repeat(64),
          version: 1,
          folder: 'Controller',
          layout: null,
          reader: null,
          suggestion: null,
          file_kind: 'timeseries',
          same_file: {
            id: stagedFile.id,
            name: stagedFile.original_name,
            run_id: run,
            status: 'completed',
          },
        },
      },
    ],
  });
  await renderUpload();
  await press('Inbox');
  const link = () => screen.getByRole('link', { name: 'Already imported · View run' });
  expect(link()).toHaveAttribute('href', '/runs/' + run);
  expect(screen.queryByText('Ready')).toBeNull();
  await press('Review Controller / plate.csv, version 1');
  expect(link()).toHaveAttribute('href', '/runs/' + run);
  expect(screen.queryByRole('button', { name: 'Import as a new run' })).toBeNull();
  expect(uploads(api)).toHaveLength(0);
});
