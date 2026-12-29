import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { APIError } from '@/lib/api/errors';
import { MetricSearchList } from '../metric-picker';

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);

it('shows a failed metric search and lists the metrics on retry', async () => {
  vi.mocked(metricsAPI.list).mockRejectedValue(new APIError(503, 'Unavailable'));
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <TestAuthProvider>
        <MetricSearchList
          toItems={(metrics) =>
            metrics.map((metric) => ({ id: metric.id, label: metric.display_name }))
          }
          onSelect={vi.fn()}
        />
      </TestAuthProvider>
    </QueryClientProvider>
  );
  expect(
    await screen.findByText('The server is unavailable. Try again shortly.')
  ).toBeInTheDocument();

  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: [metricFixture('titer', 'Titer')],
    total: 1,
  });
  await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Titer')).toBeInTheDocument();
  expect(screen.queryByText('The server is unavailable. Try again shortly.')).toBeNull();
});
