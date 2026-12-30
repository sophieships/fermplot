import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import type { SourceFileBatchReceipt } from '@/lib/api/endpoints/source-files';
import {
  approvedRevision,
  BATCH,
  batchFile,
  batchRead,
  CLOCK,
  fileId,
  fillTemplate,
  ingestButton,
  PROFILE,
  RECEIPT,
  REVISION,
  RUN,
  staged,
} from './batch-fixtures';
import {
  INGEST,
  openBatch,
  PLAN,
  plans,
  READ_BATCH,
  REVISION_ROUTE,
  STAGED_FILES,
  stubBatchApi,
} from './batch-harness';

const dropConnection = () => Promise.reject(new TypeError('Failed to fetch'));

let api: ApiFetchStub;

beforeEach(() => {
  api = stubBatchApi();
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
    api.on('post', INGEST, read);
    api.on('get', READ_BATCH, read);
    await openBatch(BATCH);

    const note = await screen.findByText(/less than 1 millisecond apart/);
    expect(note).toHaveTextContent('Rows 7 and 9 in burst.xlsx');
    expect(note).toHaveTextContent('CSV or ISO-8601 text');
    expect(screen.queryByRole('list', { name: 'Reasons' })).toBeNull();
  });

  it('retries a lost plan under its key through a rate limit, then steps until nothing is pending', async () => {
    api.on('post', PLAN, inTurn(dropConnection, refusal(429, 'Too many requests'), RECEIPT));
    api.on(
      'post',
      INGEST,
      inTurn(batchRead({ pending: 1, ingesting: 1 }), batchRead({ ingested: 2 }))
    );
    api.on('get', READ_BATCH, batchRead({ ingested: 2 }));
    api.on('get', REVISION_ROUTE, approvedRevision(CLOCK));
    api.on('get', STAGED_FILES, staged(['F1_a.csv', 'F2_b.csv']));
    const { router } = await openBatch();
    await fillTemplate('{run}_{skip}.csv');
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    fireEvent.click(ingestButton());
    await screen.findByText(/could not be confirmed/);
    fireEvent.click(ingestButton());
    await waitFor(() => expect(plans(api)).toHaveLength(2));
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    fireEvent.click(ingestButton());

    await waitFor(() => expect(api.requestsTo('post', INGEST)).toHaveLength(2));
    const [first, ...retries] = plans(api);
    expect(retries).toEqual([first, first]);
    expect(first.body).toMatchObject({
      source_profile_revision_id: REVISION,
      experiment_etags: {},
      rows: [
        { source_file_id: fileId(0), timezone: 'Europe/Berlin', run_id: RUN },
        { source_file_id: fileId(1), timezone: 'Europe/Berlin', new_run_name: 'F2' },
      ],
    });
    expect(api.lastRequest('post', INGEST).pathParams).toEqual({ batch_id: BATCH });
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
    expect(api.requestsTo('post', INGEST)).toHaveLength(2);
  });
});

async function planThenReturn() {
  api.on('get', STAGED_FILES, staged(['F1_a.csv']));
  const first = await openBatch();
  await fillTemplate('{run}_{skip}.csv');
  await waitFor(() => expect(ingestButton()).toBeEnabled());
  fireEvent.click(ingestButton());
  await waitFor(() => ingestButton());
  first.unmount();
  await openBatch();
}

it('sends a lost plan once more under its key when the screen returns, and shows the batch', async () => {
  api.on('post', PLAN, inTurn(dropConnection, RECEIPT));
  api.on('post', INGEST, batchRead({ ingested: 2 }));
  api.on('get', READ_BATCH, batchRead({ ingested: 2 }));
  api.on('get', STAGED_FILES, staged(['F1_a.csv', 'F2_b.csv']));
  const first = await openBatch();
  await fillTemplate('{run}_{skip}.csv');
  await waitFor(() => expect(ingestButton()).toBeEnabled());
  fireEvent.click(ingestButton());
  await screen.findByText(/could not be confirmed/);
  first.unmount();

  const { router } = await openBatch();
  const counts = await screen.findByRole('status');
  await waitFor(() =>
    expect(within(counts).getByText('Ingested').nextSibling).toHaveTextContent('2')
  );
  const [plan, ...again] = plans(api);
  expect(again).toEqual([plan]);
  await waitFor(() =>
    expect(router.state.location.href).toBe(
      `/data-library/source-profiles/${PROFILE}/batch?revision=${REVISION}&batch=${BATCH}`
    )
  );
  expect(router.history.length).toBe(1);
});

it('starts the batch whose plan was answered after the screen left', async () => {
  const answer = deferredReply<SourceFileBatchReceipt>();
  api.on('post', PLAN, inTurn(answer.promise, RECEIPT));
  api.on('get', STAGED_FILES, staged(['F1_a.csv']));
  const first = await openBatch();
  await fillTemplate('{run}_{skip}.csv');
  await waitFor(() => expect(ingestButton()).toBeEnabled());
  fireEvent.click(ingestButton());
  await waitFor(() => expect(plans(api)).toHaveLength(1));
  first.unmount();
  await act(async () => answer.resolve(RECEIPT));

  await openBatch();
  await waitFor(() => expect(api.requestsTo('post', INGEST)).not.toEqual([]));
  const [plan, ...again] = plans(api);
  expect(again).toEqual([plan]);
});

it.each([['a server error', () => refusal(503, 'Unavailable')]])(
  'sends the plan again under its key when the screen returns after %s',
  async (_, failure) => {
    api.on('post', PLAN, inTurn<SourceFileBatchReceipt>(failure, RECEIPT));
    await planThenReturn();
    await waitFor(() => expect(plans(api)).toHaveLength(2));
    const [plan, again] = plans(api);
    expect(again.key).toBe(plan.key);
  }
);

it.each([
  [
    'a refused row',
    () =>
      refusal(422, {
        code: 'source_file_batch_invalid',
        errors: [{ pointer: '/rows/0', code: 'run_name_taken', source_file_id: fileId(0) }],
        error_total: 1,
      }),
  ],
])('sends nothing when the screen returns after %s', async (_, failure) => {
  api.on('post', PLAN, failure);
  await planThenReturn();
  await screen.findByRole('button', { name: /^Ingest \d+ files?$/ });
  expect(plans(api)).toHaveLength(1);
});
