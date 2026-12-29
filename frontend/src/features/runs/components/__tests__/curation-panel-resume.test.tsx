import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/__tests__/test-utils';
import { curationActionFixture } from '@/lib/api/endpoints/__tests__/curation-fixtures';
import {
  ingestionJob,
  ingestionResult,
  ingestionSummary,
} from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { type CurationAction, curationAPI } from '@/lib/api/endpoints/curation';
import type { IngestionJobDetail } from '@/lib/api/endpoints/ingestions';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { APIError } from '@/lib/api/errors';
import { CurationPanel } from '../curation-panel';

const signedInAs = { role: 'scientist' } as const;
vi.mock(
  '@/lib/api/endpoints/curation',
  () =>
    ({
      curationAPI: {
        listRunActions: vi.fn(),
        listRunCurationMetrics: vi.fn(),
        reverseAction: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/curation')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: { get: vi.fn(), listForRun: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const JOB_ID = '12121212-1212-1212-1212-121212121212';
const SOURCE_A = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const SOURCE_B = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

beforeEach(() => vi.clearAllMocks());
afterEach(() => vi.useRealTimers());

async function mountWithOpenReversal() {
  vi.mocked(curationAPI.listRunActions).mockResolvedValue({
    run_id: RUN_ID,
    total: 1,
    limit: 50,
    offset: 0,
    actions: [action('dddddddd-dddd-dddd-dddd-dddddddddddd', 'remap_metric', [])],
  });
  vi.mocked(curationAPI.listRunCurationMetrics).mockResolvedValue({ metrics: [] });
  vi.mocked(ingestionsAPI.listForRun).mockResolvedValue({
    run_id: RUN_ID,
    jobs: [
      ingestionSummary({ id: JOB_ID, data_source_id: 'ds-1', status: 'running', created_at: '' }),
    ],
  });
  const onRunDataChanged = vi.fn();
  await renderWithProviders(<CurationPanel runId={RUN_ID} onRunDataChanged={onRunDataChanged} />, {
    auth: signedInAs,
  });
  return onRunDataChanged;
}

it('resumes the reversal the server holds open after a remount', async () => {
  let finish: (job: IngestionJobDetail) => void = () => {};
  vi.mocked(ingestionsAPI.get).mockReturnValue(new Promise((done) => (finish = done)));
  const onRunDataChanged = await mountWithOpenReversal();

  expect(await screen.findByRole('status')).toHaveTextContent('Reversal in progress.');
  const reverse = screen.getByRole('button', { name: 'Reverse Remap metric' });
  expect(reverse).toBeDisabled();
  expect(ingestionsAPI.listForRun).toHaveBeenCalledWith(
    RUN_ID,
    { kind: 'reverse_remap', status: ['pending', 'running'] },
    expect.any(Object)
  );
  expect(ingestionsAPI.get).toHaveBeenCalledWith(JOB_ID, expect.any(Object));

  finish(
    ingestionJob({
      id: JOB_ID,
      status: 'completed',
      result: ingestionResult({ data_revision: '9' }),
    })
  );
  await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('9'));
  expect(screen.getByText('Curation action reversed.')).toBeInTheDocument();
  expect(reverse).toBeEnabled();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(curationAPI.reverseAction).not.toHaveBeenCalled();
});

it.each(['history', 'detail'])(
  'keeps reverse available when %s reports an unfamiliar ingestion state',
  async (surface) => {
    if (surface === 'history') {
      const summary = ingestionSummary({ id: JOB_ID });
      Reflect.set(summary, 'status', 'archived_by_worker');
      vi.mocked(ingestionsAPI.listForRun).mockResolvedValueOnce({
        run_id: RUN_ID,
        jobs: [summary],
      });
    } else {
      const detail = ingestionJob({ id: JOB_ID });
      Reflect.set(detail, 'status', 'archived_by_worker');
      vi.mocked(ingestionsAPI.get).mockResolvedValueOnce(detail);
    }

    await mountWithOpenReversal();

    const reverse = await screen.findByRole('button', { name: 'Reverse Remap metric' });
    if (surface === 'detail') {
      await waitFor(() =>
        expect(ingestionsAPI.get).toHaveBeenCalledWith(JOB_ID, expect.any(Object))
      );
    }
    await waitFor(() => expect(reverse).toBeEnabled());
    await userEvent.click(reverse);
    expect(await screen.findByRole('dialog', { name: 'Reverse curation action' })).toBeVisible();
    expect(screen.queryByText('Reversal in progress.')).toBeNull();
    if (surface === 'history') expect(ingestionsAPI.get).not.toHaveBeenCalled();
  }
);

type ReplayOutcome = CurationAction['replay_outcomes'][number];

const replayed: ReplayOutcome = {
  data_source_id: SOURCE_A,
  outcome: 'replayed',
  orphan_reason: null,
};
const orphaned: ReplayOutcome = {
  data_source_id: SOURCE_B,
  outcome: 'orphaned',
  orphan_reason: 'target_missing',
};

function action(
  id: string,
  actionType: CurationAction['action_type'],
  replayOutcomes: ReplayOutcome[]
): CurationAction {
  return curationActionFixture(RUN_ID, {
    id,
    action_type: actionType,
    replay_outcomes: replayOutcomes,
    reason: null,
  });
}

it('marks an applied action that a reprocess orphaned on one of its sources and lets it be reversed', async () => {
  vi.mocked(curationAPI.listRunActions).mockResolvedValue({
    run_id: RUN_ID,
    total: 2,
    limit: 50,
    offset: 0,
    actions: [
      action('dddddddd-dddd-dddd-dddd-dddddddddddd', 'mark_suspect', [replayed]),
      action('eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee', 'edit_value', [replayed, orphaned]),
    ],
  });
  vi.mocked(curationAPI.listRunCurationMetrics).mockResolvedValue({ metrics: [] });
  vi.mocked(ingestionsAPI.listForRun).mockResolvedValue({ run_id: RUN_ID, jobs: [] });
  await renderWithProviders(<CurationPanel runId={RUN_ID} onRunDataChanged={vi.fn()} />, {
    auth: signedInAs,
  });

  const replayedRow = (await screen.findByRole('cell', { name: 'Mark suspect' })).closest('tr')!;
  const orphanedRow = screen.getByRole('cell', { name: 'Edit value' }).closest('tr')!;

  expect(within(replayedRow).getByText('Completed')).toBeInTheDocument();
  expect(within(replayedRow).queryByText('Orphaned')).not.toBeInTheDocument();
  expect(within(orphanedRow).getByText('Completed')).toBeInTheDocument();
  expect(within(orphanedRow).getByText('Orphaned')).toBeInTheDocument();
  expect(within(orphanedRow).getByRole('button', { name: 'Reverse Edit value' })).toBeEnabled();
});

it.each(['needs_review', 'completed', 'constructor'])(
  'shows unfamiliar curation status %s and replay outcomes without offering reversal',
  async (status) => {
    vi.mocked(curationAPI.listRunActions).mockResolvedValue({
      run_id: RUN_ID,
      total: 1,
      limit: 50,
      offset: 0,
      actions: [
        {
          ...action('eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee', 'mark_suspect', [
            {
              data_source_id: SOURCE_A,
              outcome: 'deferred' as ReplayOutcome['outcome'],
              orphan_reason: null,
            },
          ]),
          status: status as CurationAction['status'],
        },
      ],
    });
    vi.mocked(curationAPI.listRunCurationMetrics).mockResolvedValue({ metrics: [] });
    vi.mocked(ingestionsAPI.listForRun).mockResolvedValue({ run_id: RUN_ID, jobs: [] });
    await renderWithProviders(<CurationPanel runId={RUN_ID} onRunDataChanged={vi.fn()} />, {
      auth: signedInAs,
    });

    const row = await screen.findByRole('row', { name: /Mark suspect/ });
    expect(within(row).getByText('Unknown status')).toBeInTheDocument();
    expect(within(row).getByText('Unknown replay outcome')).toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: /Reverse/ })).not.toBeInTheDocument();
  }
);

it('stops reading reversal status after ten failed reads, keeps reversing locked, and retries on request', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.mocked(ingestionsAPI.get).mockRejectedValue(new APIError(503, 'Unavailable'));
  await mountWithOpenReversal();
  const reverse = await screen.findByRole('button', { name: 'Reverse Remap metric' });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(600_000);
  });

  expect(ingestionsAPI.get).toHaveBeenCalledTimes(10);
  expect(screen.getByText('Status unavailable')).toBeInTheDocument();
  expect(screen.getByText(/Status checks are unavailable\./)).toBeInTheDocument();
  expect(reverse).toBeDisabled();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(600_000);
  });
  expect(ingestionsAPI.get).toHaveBeenCalledTimes(10);

  vi.mocked(ingestionsAPI.get).mockResolvedValue(
    ingestionJob({
      id: JOB_ID,
      status: 'completed',
      result: ingestionResult({ data_revision: '9' }),
    })
  );
  await userEvent
    .setup({ advanceTimers: vi.advanceTimersByTime })
    .click(screen.getByRole('button', { name: 'Retry status' }));
  expect(await screen.findByText('Curation action reversed.')).toBeInTheDocument();
  expect(screen.queryByText('Status unavailable')).not.toBeInTheDocument();
  expect(reverse).toBeEnabled();
});

describe('reversing a remap', () => {
  const remapAction = action('dddddddd-dddd-dddd-dddd-dddddddddddd', 'remap_metric', []);

  beforeEach(() => {
    vi.mocked(curationAPI.listRunActions).mockResolvedValue({
      run_id: RUN_ID,
      total: 1,
      actions: [remapAction],
      limit: 50,
      offset: 0,
    });
    vi.mocked(curationAPI.listRunCurationMetrics).mockResolvedValue({ metrics: [] });
    vi.mocked(ingestionsAPI.listForRun).mockResolvedValue({ run_id: RUN_ID, jobs: [] });
    vi.mocked(curationAPI.reverseAction).mockResolvedValue({
      receipt_id: '34343434-3434-3434-3434-343434343434',
      operation: 'curation.reverse',
      idempotency_key: 'key',
      status_code: 202,
      committed_at: '2026-10-27T00:00:00Z',
      result: { kind: 'ingestion_job', id: JOB_ID },
    });
  });

  async function reverseRemap() {
    const button = await screen.findByRole('button', { name: 'Reverse Remap metric' });
    await userEvent.click(button);
    const dialog = screen.getByRole('dialog', { name: 'Reverse curation action' });
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Wrong target metric');
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Data curation' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Reverse action' }));
    return button;
  }

  async function reverseWithJob(job: Partial<IngestionJobDetail>) {
    vi.mocked(ingestionsAPI.get).mockResolvedValue(ingestionJob({ id: JOB_ID, ...job }));
    const onRunDataChanged = vi.fn();
    await renderWithProviders(
      <CurationPanel runId={RUN_ID} onRunDataChanged={onRunDataChanged} />,
      { auth: signedInAs }
    );
    await reverseRemap();
    return onRunDataChanged;
  }

  it('waits for the queued job and reports its revision once it completes', async () => {
    let finish: (job: IngestionJobDetail) => void = () => {};
    vi.mocked(ingestionsAPI.get).mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      })
    );
    const onRunDataChanged = vi.fn();
    await renderWithProviders(
      <CurationPanel runId={RUN_ID} onRunDataChanged={onRunDataChanged} />,
      { auth: signedInAs }
    );

    const button = await reverseRemap();

    await waitFor(() => expect(ingestionsAPI.get).toHaveBeenCalledWith(JOB_ID, expect.any(Object)));
    expect(button).toBeDisabled();
    expect(onRunDataChanged).not.toHaveBeenCalled();
    finish(
      ingestionJob({
        id: JOB_ID,
        status: 'completed',
        result: ingestionResult({ data_revision: '9' }),
      })
    );

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('9'));
    expect(screen.getByText('Curation action reversed.')).toBeInTheDocument();
    expect(button).toBeEnabled();
  });

  it('reports a superseded job as replaced by a newer reprocess and refreshes the run', async () => {
    const onRunDataChanged = await reverseWithJob({ status: 'superseded', result: null });

    expect(await screen.findByText('Replaced by a newer reprocess.')).toBeInTheDocument();
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith(undefined));
    expect(curationAPI.listRunActions).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('The reversal could not be completed.')).not.toBeInTheDocument();
  });

  it('shows the safe failure message and reloads history when the job is dead-lettered', async () => {
    const onRunDataChanged = await reverseWithJob({
      status: 'dead_letter',
      safe_error_message: 'Reprocessing after the metric change could not be completed.',
      curation_action_id: 'abababab-abab-abab-abab-abababababab',
    });

    expect(
      await screen.findByText('Reprocessing after the metric change could not be completed.')
    ).toBeInTheDocument();
    await waitFor(() => expect(curationAPI.listRunActions).toHaveBeenCalledTimes(2));
    expect(screen.queryByText('Curation action reversed.')).not.toBeInTheDocument();
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });
});
