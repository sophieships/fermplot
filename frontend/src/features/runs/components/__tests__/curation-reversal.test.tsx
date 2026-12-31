import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import {
  curationActionFixture,
  curationMutationFixture,
} from '@/lib/api/endpoints/__tests__/curation-fixtures';
import {
  ingestionJob,
  ingestionResult,
  ingestionSummary,
} from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { CurationAction } from '@/lib/api/endpoints/curation';
import type { IngestionJobDetail } from '@/lib/api/endpoints/ingestions';
import {
  ACTIONS,
  historyRow,
  markSuspect,
  REVERSE,
  RUN_ID,
  RUN_INGESTIONS,
  renderCuration,
  reverse,
  serveHistory,
} from './curation-fixtures';

type ReplayOutcome = CurationAction['replay_outcomes'][number];

const JOB = '/api/ingestions/{job_id}';
const JOB_ID = '12121212-1212-1212-1212-121212121212';
const jobReceipt = {
  receipt_id: '34343434-3434-3434-3434-343434343434',
  operation: 'curation.reverse' as const,
  idempotency_key: 'key',
  status_code: 202,
  committed_at: '2026-10-27T00:00:00Z',
  result: { kind: 'ingestion_job' as const, id: JOB_ID },
};
const completed = ingestionJob({
  id: JOB_ID,
  status: 'completed',
  result: ingestionResult({ data_revision: '9' }),
});
const remap = curationActionFixture(RUN_ID, { action_type: 'remap_metric' });

let api: ApiFetchStub;
const jobReads = () => api.requestsTo('get', JOB);

afterEach(() => vi.useRealTimers());

describe('reversing a quality action', () => {
  beforeEach(() => {
    api = serveHistory(markSuspect);
  });

  it('needs a reason of three characters', async () => {
    await renderCuration();
    await userEvent.click(await screen.findByRole('button', { name: 'Reverse Mark suspect' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Reverse curation action' }));
    await userEvent.click(dialog.getByRole('button', { name: 'Reverse action' }));

    expect(screen.getByText('Reason must be at least 3 characters.')).toBeInTheDocument();
    expect(api.requestsTo('post', REVERSE)).toHaveLength(0);
  });

  it.each([{}, { receipt_id: jobReceipt.receipt_id }])(
    'sends the reason and follows no job, with extra response fields %j',
    async (extraFields) => {
      api.on('post', REVERSE, {
        ...curationMutationFixture(RUN_ID, { action_type: 'reverse_action', status: 'reversed' }),
        ...extraFields,
      });
      const { onRunDataChanged } = await renderCuration();
      await reverse('Mark suspect', 'Entered on wrong row');

      await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
      const { pathParams, body, headers } = api.lastRequest('post', REVERSE);
      expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
      expect(pathParams.action_id).toBe(markSuspect.id);
      expect(body).toEqual({ reason: 'Entered on wrong row', change_reason: 'data_curation' });
      expect(jobReads()).toHaveLength(0);
    }
  );
});

describe('reversing a remap', () => {
  beforeEach(() => {
    api = serveHistory(remap);
    api.on('post', REVERSE, jobReceipt);
  });

  it.each([{}, { run_data_revisions: [] }])(
    'waits for the queued job and reports its revision, with extra receipt fields %j',
    async (extraFields) => {
      const job = deferredReply<IngestionJobDetail>();
      api.on('post', REVERSE, { ...jobReceipt, ...extraFields });
      api.on('get', JOB, job.promise);
      const { onRunDataChanged } = await renderCuration();
      const button = await reverse('Remap metric', 'Wrong target metric');

      await waitFor(() => expect(jobReads()).toHaveLength(1));
      expect(api.lastRequest('post', REVERSE).pathParams.action_id).toBe(remap.id);
      expect(api.lastRequest('post', REVERSE).headers.get('Idempotency-Key')).toMatch(/^ui-/);
      expect(jobReads()[0].pathParams.job_id).toBe(JOB_ID);
      expect(button).toBeDisabled();
      expect(screen.queryByText('Curation action reversed.')).not.toBeInTheDocument();
      expect(onRunDataChanged).not.toHaveBeenCalled();

      await act(async () => job.resolve(completed));
      await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('9'));
      expect(screen.getByText('Curation action reversed.')).toBeInTheDocument();
      expect(button).toBeEnabled();
    }
  );

  it('reports a superseded job as replaced by a newer reprocess and refreshes the run', async () => {
    api.on('get', JOB, ingestionJob({ id: JOB_ID, status: 'superseded' }));
    const { onRunDataChanged } = await renderCuration();
    await reverse('Remap metric', 'Wrong target metric');

    expect(await screen.findByText('Replaced by a newer reprocess.')).toBeInTheDocument();
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith(undefined));
    expect(api.requestsTo('get', ACTIONS)).toHaveLength(2);
    expect(screen.queryByText('The reversal could not be completed.')).not.toBeInTheDocument();
  });

  it('shows the safe failure message and reloads history when the job is dead-lettered', async () => {
    const failure = 'Reprocessing after the metric change could not be completed.';
    api.on(
      'get',
      JOB,
      ingestionJob({ id: JOB_ID, status: 'dead_letter', safe_error_message: failure })
    );
    const { onRunDataChanged } = await renderCuration();
    await reverse('Remap metric', 'Wrong target metric');

    expect(await screen.findByText(failure)).toBeInTheDocument();
    await waitFor(() => expect(api.requestsTo('get', ACTIONS)).toHaveLength(2));
    expect(screen.queryByText('Curation action reversed.')).not.toBeInTheDocument();
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });
});

describe('a reversal the server holds open', () => {
  const serveOpen = (status = 'running') =>
    api.on('get', RUN_INGESTIONS, {
      run_id: RUN_ID,
      jobs: [{ ...ingestionSummary({ id: JOB_ID }), status: status as 'running' }],
    });

  beforeEach(() => {
    api = serveHistory(remap);
    serveOpen();
  });

  it('is resumed after a remount', async () => {
    const job = deferredReply<IngestionJobDetail>();
    api.on('get', JOB, job.promise);
    const { onRunDataChanged } = await renderCuration();

    expect(await screen.findByRole('status')).toHaveTextContent('Reversal in progress.');
    const button = await screen.findByRole('button', { name: 'Reverse Remap metric' });
    expect(button).toBeDisabled();
    const { pathParams, query } = api.lastRequest('get', RUN_INGESTIONS);
    expect(pathParams).toEqual({ run_id: RUN_ID });
    expect(query.get('kind')).toBe('reverse_remap');
    expect(query.getAll('status')).toEqual(['pending', 'running']);
    expect(jobReads()[0].pathParams.job_id).toBe(JOB_ID);

    await act(async () => job.resolve(completed));
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('9'));
    expect(screen.getByText('Curation action reversed.')).toBeInTheDocument();
    expect(button).toBeEnabled();
    expect(screen.queryByText('Reversal in progress.')).not.toBeInTheDocument();
    expect(api.requestsTo('post', REVERSE)).toHaveLength(0);
  });

  it.each(['history', 'detail'])(
    'leaves reversing available when %s reports an unfamiliar ingestion state',
    async (surface) => {
      const unfamiliar = 'archived_by_worker';
      if (surface === 'history') serveOpen(unfamiliar);
      api.on('get', JOB, { ...ingestionJob({ id: JOB_ID }), status: unfamiliar as 'running' });
      await renderCuration();

      const button = await screen.findByRole('button', { name: 'Reverse Remap metric' });
      if (surface === 'detail') await waitFor(() => expect(jobReads()).toHaveLength(1));
      await waitFor(() => expect(button).toBeEnabled());
      await userEvent.click(button);
      expect(await screen.findByRole('dialog', { name: 'Reverse curation action' })).toBeVisible();
      expect(screen.queryByText('Reversal in progress.')).not.toBeInTheDocument();
      if (surface === 'history') expect(jobReads()).toHaveLength(0);
    }
  );

  it('stops reading status after ten failed reads, keeps reversing locked, and retries on request', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.on('get', JOB, refusal(503, 'Unavailable'));
    await renderCuration();
    const button = await screen.findByRole('button', { name: 'Reverse Remap metric' });
    const wait = () => act(async () => void (await vi.advanceTimersByTimeAsync(600_000)));
    await wait();

    expect(jobReads()).toHaveLength(10);
    expect(screen.getByText('Status unavailable')).toBeInTheDocument();
    expect(screen.getByText(/Status checks are unavailable\./)).toBeInTheDocument();
    expect(button).toBeDisabled();
    await wait();
    expect(jobReads()).toHaveLength(10);

    api.on('get', JOB, completed);
    await userEvent
      .setup({ advanceTimers: vi.advanceTimersByTime })
      .click(screen.getByRole('button', { name: 'Retry status' }));
    expect(await screen.findByText('Curation action reversed.')).toBeInTheDocument();
    expect(screen.queryByText('Status unavailable')).not.toBeInTheDocument();
    expect(button).toBeEnabled();
  });

  it('is read every 2 s through a transient failure until it ends, and settles once', async () => {
    vi.useFakeTimers();
    const pending = ingestionJob({ id: JOB_ID, status: 'pending' });
    const advance = (ms: number) =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
        await vi.advanceTimersByTimeAsync(0);
      });
    api.on('get', JOB, inTurn(pending, refusal(503, 'Unavailable'), completed));
    const { onRunDataChanged } = await renderCuration();
    await advance(50);
    expect(screen.getByRole('status')).toHaveTextContent('Reversal in progress.');
    expect(jobReads()).toHaveLength(1);

    await advance(1900);
    expect(jobReads()).toHaveLength(1);
    await advance(100);
    expect(jobReads()).toHaveLength(2);
    await advance(60_000);
    expect(jobReads()).toHaveLength(3);
    expect(onRunDataChanged.mock.calls).toEqual([['9']]);
    expect(screen.queryByText('Reversal in progress.')).not.toBeInTheDocument();
  });

  it('is given up at once when access to its job is refused', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.on('get', JOB, refusal(404, 'Not Found'));
    await renderCuration();

    expect(await screen.findByText('Not Found')).toBeInTheDocument();
    expect(screen.queryByText('Reversal in progress.')).not.toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Reverse Remap metric' })).toBeEnabled();
    await act(async () => void (await vi.advanceTimersByTimeAsync(60_000)));
    expect(jobReads()).toHaveLength(1);
  });
});

describe('what a reprocess did to an action', () => {
  const replayed: ReplayOutcome = {
    data_source_id: 'source-a',
    outcome: 'replayed',
    orphan_reason: null,
  };
  const orphaned: ReplayOutcome = {
    data_source_id: 'source-b',
    outcome: 'orphaned',
    orphan_reason: 'target_missing',
  };

  it('marks an applied action orphaned on one of its sources and lets it be reversed', async () => {
    serveHistory(
      { ...markSuspect, replay_outcomes: [replayed] },
      {
        ...markSuspect,
        id: 'edit',
        action_type: 'edit_value',
        replay_outcomes: [replayed, orphaned],
      }
    );
    await renderCuration();

    const replayedRow = await historyRow('Mark suspect');
    expect(replayedRow.getByText('Completed')).toBeInTheDocument();
    expect(replayedRow.queryByText('Orphaned')).not.toBeInTheDocument();
    const orphanedRow = await historyRow('Edit value');
    expect(orphanedRow.getByText('Completed')).toBeInTheDocument();
    expect(orphanedRow.getByText('Orphaned')).toBeInTheDocument();
    await waitFor(() =>
      expect(orphanedRow.getByRole('button', { name: 'Reverse Edit value' })).toBeEnabled()
    );
  });

  it.each(['needs_review', 'completed', 'constructor'])(
    'shows unfamiliar curation status %s and replay outcomes without offering reversal',
    async (status) => {
      const outcome = 'deferred' as ReplayOutcome['outcome'];
      serveHistory({
        ...markSuspect,
        status: status as CurationAction['status'],
        replay_outcomes: [{ ...replayed, outcome }],
      });
      await renderCuration();

      const row = await historyRow('Mark suspect');
      expect(row.getByText('Unknown status')).toBeInTheDocument();
      expect(row.getByText('Unknown replay outcome')).toBeInTheDocument();
      expect(row.queryByRole('button', { name: /Reverse/ })).not.toBeInTheDocument();
    }
  );
});
