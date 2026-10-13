import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/api/errors';
import { useMetricMutations } from '../hooks/use-metric-mutations';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const mocks = vi.hoisted(() => ({
  create: vi.fn(),
  toastError: vi.fn(),
  toastSuccess: vi.fn(),
}));
vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { create: mocks.create },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);
vi.mock('sonner', () => ({
  toast: { error: mocks.toastError, success: mocks.toastSuccess },
}));

function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const Wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return Wrapper;
}

beforeEach(() => {
  mocks.create.mockReset();
  mocks.toastError.mockReset();
  mocks.toastSuccess.mockReset();
});

describe('useMetricMutations', () => {
  it('shows the validation message from a 422 detail array as the toast text', async () => {
    mocks.create.mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', {
        detail: [
          {
            type: 'value_error',
            loc: ['body', 'molar_mass'],
            msg: 'Value error, molar_mass must be positive',
          },
        ],
      })
    );
    const { result } = renderHook(() => useMetricMutations(), { wrapper: setup() });

    act(() => result.current.create.mutate({ display_name: 'Titer', molar_mass: 0 }));

    await waitFor(() => expect(mocks.toastError).toHaveBeenCalledTimes(1));
    expect(mocks.toastError).toHaveBeenCalledWith('Value error, molar_mass must be positive');
  });

  it('tells a non-admin that only a platform administrator can change metrics', async () => {
    mocks.create.mockRejectedValue(new APIError(403, 'Forbidden', { detail: 'Forbidden' }));
    const { result } = renderHook(() => useMetricMutations(), { wrapper: setup() });

    act(() => result.current.create.mutate({ display_name: 'Titer' }));

    await waitFor(() =>
      expect(mocks.toastError).toHaveBeenCalledWith(
        'Only a platform administrator can change metrics.'
      )
    );
  });
});
