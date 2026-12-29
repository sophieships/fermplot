import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { curationMutationFixture } from '@/lib/api/endpoints/__tests__/curation-fixtures';
import { curationAPI } from '@/lib/api/endpoints/curation';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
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
        listMetricMeasurements: vi.fn(),
        markInvalid: vi.fn(),
        markSuspect: vi.fn(),
        restoreQuality: vi.fn(),
        addDeviationNote: vi.fn(),
        editValue: vi.fn(),
        reverseAction: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/curation')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: {
        get: vi.fn(),
        listForRun: vi.fn(async () => ({ run_id: '', jobs: [] })),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const jobId = '12121212-1212-1212-1212-121212121212';
const action = { ...curationMutationFixture(runId), action_type: 'remap_metric' as const };

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(curationAPI.listRunActions).mockResolvedValue({
    run_id: runId,
    total: 1,
    actions: [action],
    limit: 50,
    offset: 0,
  });
  vi.mocked(curationAPI.listRunCurationMetrics).mockResolvedValue({ metrics: [] });
  vi.mocked(ingestionsAPI.get).mockReturnValue(new Promise(() => {}));
});

it('follows the queued job when a reversal receipt also carries run_data_revisions', async () => {
  vi.mocked(curationAPI.reverseAction).mockResolvedValue({
    receipt_id: '34343434-3434-3434-3434-343434343434',
    operation: 'curation.reverse',
    idempotency_key: 'key',
    status_code: 202,
    committed_at: '2026-10-27T00:00:00Z',
    result: { kind: 'ingestion_job', id: jobId },
    run_data_revisions: [],
  } as Awaited<ReturnType<typeof curationAPI.reverseAction>>);
  const onRunDataChanged = vi.fn();
  const client = createTestQueryClient();
  render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });

  await userEvent.click(await screen.findByRole('button', { name: 'Reverse Remap metric' }));
  const dialog = screen.getByRole('dialog', { name: 'Reverse curation action' });
  await userEvent.type(within(dialog).getByLabelText('Reason'), 'Wrong target metric');
  await userEvent.click(within(dialog).getByRole('radio', { name: 'Data curation' }));
  await userEvent.click(within(dialog).getByRole('button', { name: 'Reverse action' }));

  await waitFor(() => expect(ingestionsAPI.get).toHaveBeenCalledWith(jobId, expect.any(Object)));
  expect(screen.queryByText('Curation action reversed.')).toBeNull();
  expect(onRunDataChanged).not.toHaveBeenCalled();
});
