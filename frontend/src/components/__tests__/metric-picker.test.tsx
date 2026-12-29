import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { MetricSearchList } from '../metric-picker';

it('shows a failed metric search and lists the metrics on retry', async () => {
  const api = stubApiFetch();
  api.on('get', '/api/metrics', jsonResponse({}, { status: 503 }));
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

  api.on('get', '/api/metrics', {
    metrics: [metricFixture('titer', 'Titer')],
    total: 1,
    limit: 50,
    offset: 0,
  });
  await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Titer')).toBeInTheDocument();
  expect(screen.queryByText('The server is unavailable. Try again shortly.')).toBeNull();
});
