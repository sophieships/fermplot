import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RunStatus } from '@/features/runs/types';
import type { RunDetail } from '@/lib/validation/runs.schema';
import RunDetailPage from '../page';

const state = vi.hoisted(() => ({
  runId: 'run-a',
  push: vi.fn(),
  get: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: state.runId }),
  useRouter: () => ({ push: state.push }),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    get: state.get,
    getEvents: vi.fn().mockResolvedValue({ events: [], total: 0 }),
  },
}));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function run(id: string, name: string): RunDetail {
  return {
    id,
    name,
    status: RunStatus.COMPLETED,
    created_at: '2026-07-17T00:00:00Z',
    updated_at: '2026-07-17T00:00:00Z',
    run_metadata: {},
  };
}

describe('RunDetailPage request ownership', () => {
  beforeEach(() => {
    state.runId = 'run-a';
    state.get.mockReset();
    state.push.mockReset();
  });

  it('aborts and ignores a prior run response after navigation', async () => {
    const first = deferred<RunDetail>();
    const second = deferred<RunDetail>();
    let firstSignal: AbortSignal | undefined;
    state.get.mockImplementation((runId: string, config?: { signal?: AbortSignal }) => {
      if (runId === 'run-a') {
        firstSignal = config?.signal;
        return first.promise;
      }
      return second.promise;
    });

    const view = render(<RunDetailPage />);
    await waitFor(() => expect(state.get).toHaveBeenCalledWith('run-a', expect.anything()));

    state.runId = 'run-b';
    view.rerender(<RunDetailPage />);
    await waitFor(() => expect(state.get).toHaveBeenCalledWith('run-b', expect.anything()));
    expect(firstSignal?.aborted).toBe(true);

    second.resolve(run('run-b', 'Run B'));
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run B');

    first.resolve(run('run-a', 'Run A'));
    await waitFor(() => expect(screen.getByTestId('run-detail-title')).toHaveTextContent('Run B'));
  });
});
