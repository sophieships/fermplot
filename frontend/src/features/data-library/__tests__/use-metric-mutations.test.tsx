import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { toast } from '@/__tests__/toast-mock';
import { APIError } from '@/lib/api/errors';
import { useMetricMutations } from '../hooks/use-metric-mutations';

const mocks = vi.hoisted(() => ({
  create: vi.fn(),
  update: vi.fn(),
}));
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { create: mocks.create, update: mocks.update },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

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
  mocks.update.mockReset();
});

describe('useMetricMutations', () => {
  it('shows the validation message from a 422 detail array as the toast text', async () => {
    mocks.create.mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', {
        detail: [
          {
            type: 'value_error',
            loc: ['body', 'validation_max'],
            msg: 'Value error, validation_max must be greater than validation_min',
          },
        ],
      })
    );
    const { result } = renderHook(() => useMetricMutations(), { wrapper: setup() });

    act(() => result.current.create.mutate({ display_name: 'Titer' }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(toast.error).toHaveBeenCalledWith(
      'Value error, validation_max must be greater than validation_min'
    );
  });

  it('tells a non-admin that only a platform administrator can change metrics', async () => {
    mocks.create.mockRejectedValue(new APIError(403, 'Forbidden', { detail: 'Forbidden' }));
    const { result } = renderHook(() => useMetricMutations(), { wrapper: setup() });

    act(() => result.current.create.mutate({ display_name: 'Titer' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Only a platform administrator can change metrics.')
    );
  });

  it('shows the shared busy message for a 409 command_busy, not the duplicate-code message', async () => {
    mocks.update.mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'command_busy' } })
    );
    const { result } = renderHook(() => useMetricMutations(), { wrapper: setup() });

    act(() => result.current.update.mutate({ code: 'titer', data: { description: 'x' } }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Another command is still running. Try again in a moment.'
      )
    );
  });

  it('keeps the duplicate-code message for an uncoded 409 on create', async () => {
    mocks.create.mockRejectedValue(
      new APIError(409, 'Conflict', { detail: "Metric with code 'titer' already exists" })
    );
    const { result } = renderHook(() => useMetricMutations(), { wrapper: setup() });

    act(() => result.current.create.mutate({ display_name: 'Titer' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('A metric with this code already exists.')
    );
  });
});
