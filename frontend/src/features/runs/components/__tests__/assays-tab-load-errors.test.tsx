import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { makeAssay, makeSample } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { AssaysTab } from '../assays-tab';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
  }),
}));

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({
      unitsAPI: { list: vi.fn(async () => []) },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>
);

vi.mock(
  '@/lib/api/endpoints/samples',
  () =>
    ({
      samplesAPI: { listAllRun: vi.fn(), create: vi.fn() },
      assayResultsAPI: { listAllRun: vi.fn(), create: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/samples')>
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

function renderTab() {
  const client = createTestQueryClient();
  return render(
    <QueryClientProvider client={client}>
      <AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />
    </QueryClientProvider>
  );
}

describe('AssaysTab load errors', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 0 });
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [makeSample({ id: 's1', run_id: RUN_ID, sample_time_hours: 2 })],
      total: 1,
      truncated: false,
    });
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [
        makeAssay({
          id: 'r1',
          sample_id: 's1',
          run_id: RUN_ID,
          metric_code: 'glucose',
          metric_display_name: 'Glucose',
        }),
      ],
      total: 1,
      truncated: false,
    });
  });

  it('reports a failed results read and reads again on retry', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockRejectedValueOnce(new Error('Results are offline.'));
    renderTab();

    expect(await screen.findByRole('alert')).toHaveTextContent('Results are offline.');
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('Glucose')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    const samples = within(screen.getByRole('table', { name: 'Samples' }));
    expect(samples.getByText('Analytical sample')).toBeInTheDocument();
    expect(samples.getByText('Default')).toBeInTheDocument();
  });
});
