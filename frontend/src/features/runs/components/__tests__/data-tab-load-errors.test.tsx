import { QueryClientProvider } from '@tanstack/react-query';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { getData: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: { listForRun: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { DataTab } from '@/features/runs/components/data-tab';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { runsAPI } from '@/lib/api/endpoints/runs';

const RUN_ID = 'run-1';

function renderTab() {
  const client = createTestQueryClient();
  return renderAt(
    `/runs/${RUN_ID}`,
    <DataTab
      runName="Test Run"
      catalogFingerprint={'a'.repeat(64)}
      runId={RUN_ID}
      dataRevision="0"
      hasGasSource={false}
    />,
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    }
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(ingestionsAPI.listForRun).mockResolvedValue({ run_id: RUN_ID, jobs: [] });
});

describe('DataTab load errors', () => {
  it('fails the whole dataset when a companion cannot be read', async () => {
    vi.mocked(runsAPI.getData).mockRejectedValue(new Error('Scientific dataset unavailable'));
    await renderTab();
    expect(await screen.findByRole('alert')).toHaveTextContent('Scientific dataset unavailable');
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();

    const before = vi.mocked(runsAPI.getData).mock.calls.length;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() =>
      expect(vi.mocked(runsAPI.getData).mock.calls.length).toBeGreaterThan(before)
    );
  });
});
