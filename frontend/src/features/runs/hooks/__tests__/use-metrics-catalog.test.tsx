import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { expect, it, vi } from 'vitest';
import { useMetricMutations } from '@/features/data-library/hooks/use-metric-mutations';
import { useMetricsCatalog } from '../use-metrics-catalog';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const mocks = vi.hoisted(() => ({ create: vi.fn(), list: vi.fn() }));
vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { create: mocks.create, list: mocks.list },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

it('refetches a mounted metrics catalog after a metric is created', async () => {
  mocks.list.mockResolvedValue({ metrics: [], total: 0, limit: 200, offset: 0 });
  mocks.create.mockResolvedValue({ code: 'titer_ab' });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(
    () => ({ catalog: useMetricsCatalog(), mutations: useMetricMutations() }),
    { wrapper }
  );
  await waitFor(() => expect(result.current.catalog.isSuccess).toBe(true));
  expect(mocks.list).toHaveBeenCalledTimes(1);

  act(() => result.current.mutations.create.mutate({ display_name: 'Titer AB' }));

  await waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(2));
});
