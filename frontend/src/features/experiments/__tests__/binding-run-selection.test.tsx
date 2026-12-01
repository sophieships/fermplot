import { QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { BindingRunSelection } from '../components/binding-selection';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: 'admin' } },
    isSwitching: false,
  }),
}));
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);

beforeEach(() => {
  vi.mocked(runsAPI.list).mockReset();
});

it('notifies once per refused run read and recovers on a later successful read', async () => {
  const list = vi.mocked(runsAPI.list);
  list.mockRejectedValue(new APIError(403, 'Forbidden'));
  const client = createTestQueryClient();
  const onDenied = vi.fn();
  function renderSelection(notify: () => void) {
    return (
      <QueryClientProvider client={client}>
        <BindingRunSelection
          selectedIds={[]}
          disabled={false}
          onSelect={vi.fn()}
          onDenied={notify}
        />
      </QueryClientProvider>
    );
  }

  const { rerender } = render(renderSelection(onDenied), { reactStrictMode: true });
  const unavailable = await screen.findByText(/This experiment design is unavailable/);
  expect(unavailable).toBeVisible();
  expect(onDenied).toHaveBeenCalledTimes(1);

  rerender(renderSelection(() => onDenied()));
  expect(onDenied).toHaveBeenCalledTimes(1);

  list.mockResolvedValue({ runs: [], total: 0, offset: 0, limit: 20 });
  await act(() => client.refetchQueries());
  expect(await screen.findByText('No unassigned runs are available.')).toBeVisible();
  expect(unavailable).not.toBeInTheDocument();
  expect(onDenied).toHaveBeenCalledTimes(1);

  list.mockRejectedValue(new APIError(403, 'Forbidden'));
  await act(() => client.refetchQueries());
  expect(await screen.findByText(/This experiment design is unavailable/)).toBeVisible();
  expect(onDenied).toHaveBeenCalledTimes(2);
});
