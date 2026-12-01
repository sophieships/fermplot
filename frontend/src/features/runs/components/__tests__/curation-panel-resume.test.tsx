import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { curationActionFixture } from '@/lib/api/endpoints/__tests__/curation-fixtures';
import type { CurationAction } from '@/lib/api/endpoints/curation';
import { curationAPI } from '@/lib/api/endpoints/curation';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { APIError } from '@/lib/api/errors';
import { CurationPanel } from '../curation-panel';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: 'scientist' } },
  }),
}));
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
const getIngestion = vi.hoisted(() => vi.fn());

vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: { get: getIngestion, listForRun: vi.fn() },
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
    jobs: [{ id: JOB_ID, data_source_id: 'ds-1', status: 'running', created_at: '' }],
  });
  const onRunDataChanged = vi.fn();
  await renderWithProviders(<CurationPanel runId={RUN_ID} onRunDataChanged={onRunDataChanged} />);
  return onRunDataChanged;
}

it('resumes the reversal the server holds open after a remount', async () => {
  let finish: (job: unknown) => void = () => {};
  getIngestion.mockReturnValue(new Promise((done) => (finish = done)));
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

  finish({ id: JOB_ID, status: 'completed', result: { data_revision: '9' } });
  await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('9'));
  expect(screen.getByText('Curation action reversed.')).toBeInTheDocument();
  expect(reverse).toBeEnabled();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(curationAPI.reverseAction).not.toHaveBeenCalled();
});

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
  await renderWithProviders(<CurationPanel runId={RUN_ID} onRunDataChanged={vi.fn()} />);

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
    await renderWithProviders(<CurationPanel runId={RUN_ID} onRunDataChanged={vi.fn()} />);

    const row = await screen.findByRole('row', { name: /Mark suspect/ });
    expect(within(row).getByText('Unknown status')).toHaveClass('bg-status-neutral-bg');
    expect(within(row).getByText('Unknown replay outcome')).toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: /Reverse/ })).not.toBeInTheDocument();
  }
);

it('stops reading reversal status after ten failed reads, keeps reversing locked, and retries on request', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  getIngestion.mockRejectedValue(new APIError(503, 'Unavailable'));
  await mountWithOpenReversal();
  const reverse = await screen.findByRole('button', { name: 'Reverse Remap metric' });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(600_000);
  });

  expect(ingestionsAPI.get).toHaveBeenCalledTimes(10);
  expect(screen.getByRole('alert')).toHaveTextContent('Reversal status could not be read.');
  expect(reverse).toBeDisabled();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(600_000);
  });
  expect(ingestionsAPI.get).toHaveBeenCalledTimes(10);

  getIngestion.mockResolvedValue({
    id: JOB_ID,
    status: 'completed',
    result: { data_revision: '9' },
  });
  await userEvent
    .setup({ advanceTimers: vi.advanceTimersByTime })
    .click(screen.getByRole('button', { name: 'Retry status' }));
  expect(await screen.findByText('Curation action reversed.')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(reverse).toBeEnabled();
});
