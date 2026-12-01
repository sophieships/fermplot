import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { sessionStore } from '@/__tests__/session-storage';
import type { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError, NetworkError } from '@/lib/api/errors';
import BatchView from '../batch-view';
import {
  approvedRevision,
  BATCH,
  batchRead,
  ELAPSED,
  fileId,
  fillTemplate,
  ingestButton,
  PROFILE,
  profileRead,
  RECEIPT,
  REVISION,
  RUN,
  run,
  staged,
} from './batch-fixtures';

const files = vi.hoisted(() => ({
  list: vi.fn(),
  planBatch: vi.fn(),
  ingestBatch: vi.fn(),
  readBatch: vi.fn(),
}));
const profiles = vi.hoisted(() => ({ get: vi.fn(), revision: vi.fn() }));
const runs = vi.hoisted(() => ({ list: vi.fn<typeof runsAPI.list>() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: files }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
vi.mock(
  '@/lib/api/endpoints/source-profiles',
  () =>
    ({ sourceProfilesAPI: profiles }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-profiles')
    >
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () => ({ runsAPI: runs }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null, isSwitching: false }),
}));

function open(names: string[]) {
  files.list.mockResolvedValue(staged(names));
  return renderAt(
    `/data-library/source-profiles/${PROFILE}/batch?revision=${REVISION}`,
    <QueryClientProvider client={createTestQueryClient()}>
      <BatchView profileId={PROFILE} revisionId={REVISION} batchId={null} />
    </QueryClientProvider>
  );
}

async function planThenReturn() {
  const first = await open(['F1_a.csv']);
  await fillTemplate('{run}_{skip}.csv');
  await waitFor(() => expect(ingestButton()).toBeEnabled());
  fireEvent.click(ingestButton());
  await waitFor(() => ingestButton());
  first.unmount();
  await open(['F1_a.csv']);
}

beforeEach(() => {
  vi.clearAllMocks();
  for (const mock of Object.values(files)) mock.mockReset();
  sessionStore();
  profiles.get.mockResolvedValue(profileRead());
  profiles.revision.mockResolvedValue(approvedRevision(ELAPSED));
  runs.list.mockResolvedValue({ runs: [run(RUN, 'F1')], total: 1, limit: 200, offset: 0 });
  files.ingestBatch.mockResolvedValue(batchRead());
  files.readBatch.mockResolvedValue(batchRead());
});

it('sends a lost plan once more under its key when the screen returns, and shows the batch', async () => {
  files.planBatch.mockRejectedValueOnce(new NetworkError('Response lost'));
  files.planBatch.mockResolvedValueOnce(RECEIPT);
  files.ingestBatch.mockResolvedValue(batchRead({ ingested: 2 }));
  files.readBatch.mockResolvedValue(batchRead({ ingested: 2 }));
  const first = await open(['F1_a.csv', 'F2_b.csv']);
  await fillTemplate('{run}_{skip}.csv');
  await waitFor(() => expect(ingestButton()).toBeEnabled());
  fireEvent.click(ingestButton());
  await screen.findByText(/could not be confirmed/);
  first.unmount();

  const { router } = await open(['F1_a.csv', 'F2_b.csv']);
  const counts = await screen.findByRole('status');
  await waitFor(() =>
    expect(within(counts).getByText('Ingested').nextSibling).toHaveTextContent('2')
  );
  const [[body, key], ...again] = files.planBatch.mock.calls;
  expect(again).toEqual([[body, key]]);
  await waitFor(() =>
    expect(router.state.location.href).toBe(
      `/data-library/source-profiles/${PROFILE}/batch?revision=${REVISION}&batch=${BATCH}`
    )
  );
  expect(router.history.length).toBe(1);
});

it('starts the batch whose plan was answered after the screen left', async () => {
  let answer!: (receipt: typeof RECEIPT) => void;
  files.planBatch.mockReturnValueOnce(
    new Promise((resolve) => {
      answer = resolve;
    })
  );
  files.planBatch.mockResolvedValueOnce(RECEIPT);
  const first = await open(['F1_a.csv']);
  await fillTemplate('{run}_{skip}.csv');
  await waitFor(() => expect(ingestButton()).toBeEnabled());
  fireEvent.click(ingestButton());
  await waitFor(() => expect(files.planBatch).toHaveBeenCalledTimes(1));
  first.unmount();
  await act(async () => answer(RECEIPT));

  await open(['F1_a.csv']);
  await waitFor(() => expect(files.ingestBatch).toHaveBeenCalled());
  const [[body, key], ...again] = files.planBatch.mock.calls;
  expect(again).toEqual([[body, key]]);
});

it.each([
  ['a lost response', new NetworkError('Response lost')],
  ['a server error', new APIError(503, 'Service Unavailable', {})],
  ['a rate limit', new APIError(429, 'Too Many Requests', {})],
  ['a busy command', new APIError(409, 'Conflict', { detail: { code: 'command_busy' } })],
])('sends the plan again under its key when the screen returns after %s', async (_, failure) => {
  files.planBatch.mockRejectedValueOnce(failure).mockResolvedValueOnce(RECEIPT);
  await planThenReturn();
  await waitFor(() => expect(files.planBatch).toHaveBeenCalledTimes(2));
  const [[, key], [, again]] = files.planBatch.mock.calls;
  expect(again).toBe(key);
});

it.each([
  [
    'a refused row',
    new APIError(422, 'Unprocessable Content', {
      detail: {
        code: 'source_file_batch_invalid',
        errors: [{ pointer: '/rows/0', code: 'run_name_taken', source_file_id: fileId(0) }],
        error_total: 1,
      },
    }),
  ],
  ['a changed study', new APIError(412, 'Precondition Failed', {})],
  [
    'a key held for another plan',
    new APIError(409, 'Conflict', { detail: { code: 'idempotency_key_mismatch' } }),
  ],
])('sends nothing when the screen returns after %s', async (_, failure) => {
  files.planBatch.mockRejectedValueOnce(failure);
  await planThenReturn();
  await screen.findByRole('button', { name: /^Ingest \d+ files?$/ });
  expect(files.planBatch).toHaveBeenCalledTimes(1);
});
