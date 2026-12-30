import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import type { SourceFileBatch, SourceFileBatchReceipt } from '@/lib/api/endpoints/source-files';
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

  it('keeps recovery and failure controls above paged Excel rows for a large batch', async () => {
    const code = 'value_not_numeric';
    const workbooks = Array.from({ length: 998 }, (_, i) =>
      batchFile(i, {
        status: 'ingested',
        filename: `burst-${i + 1}.xlsx`,
        excel_time_rows: [i + 2, i + 3],
      })
    );
    api.on('post', INGEST, refusal(500, 'Step interrupted'));
    api.on(
      'get',
      READ_BATCH,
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
    await openBatch(BATCH);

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
    api.on('post', INGEST, read);
    api.on('get', READ_BATCH, read);
    const saved = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:failures');
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockReturnValue();
    await openBatch(BATCH);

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
    expect(plans(api)).toEqual([]);

    fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    expect(click.mock.contexts).toEqual([
      expect.objectContaining({ download: `batch-${BATCH}-failures.csv` }),
    ]);
    const records = (await (saved.mock.calls[0][0] as Blob).text()).split('\r\n');
    expect(records).toHaveLength(401);
    expect(records[0]).toBe('file,status,code,message,row,column,cell');
    expect(records[1]).toBe('run-0.csv,failed,layout_not_matched,,4,B,n/a');
  });
});

it('shows why the batch outcome failed to load and reads it again on retry', async () => {
  const failure = () => refusal(503, 'Batch read unavailable');
  api.on('post', INGEST, inTurn(refusal(409, 'Step refused'), batchRead()));
  api.on('get', READ_BATCH, inTurn<SourceFileBatch>(failure, failure, batchRead()));
  await openBatch(BATCH);

  expect(await screen.findByText('Batch read unavailable')).toBeVisible();
  expect(screen.getByText('Step refused')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('progressbar', { name: 'Ingest progress' })).toBeVisible();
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

it.each([
  ['a lost response', dropConnection],
  ['a server error', () => refusal(503, 'Unavailable')],
  ['a rate limit', () => refusal(429, 'Too many requests')],
  ['a busy command', () => refusal(409, { code: 'command_busy' })],
])('sends the plan again under its key when the screen returns after %s', async (_, failure) => {
  api.on('post', PLAN, inTurn<SourceFileBatchReceipt>(failure, RECEIPT));
  await planThenReturn();
  await waitFor(() => expect(plans(api)).toHaveLength(2));
  const [plan, again] = plans(api);
  expect(again.key).toBe(plan.key);
});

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
  ['a changed study', () => refusal(412, 'Changed')],
  ['a key held for another plan', () => refusal(409, { code: 'idempotency_key_mismatch' })],
])('sends nothing when the screen returns after %s', async (_, failure) => {
  api.on('post', PLAN, failure);
  await planThenReturn();
  await screen.findByRole('button', { name: /^Ingest \d+ files?$/ });
  expect(plans(api)).toHaveLength(1);
});
